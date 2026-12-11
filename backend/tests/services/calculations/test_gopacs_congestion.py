"""Unit tests for GOPACS IDCONS congestion clearing and ATR85/TDTR DOE engine."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

import pytest

from app.services.calculations.gopacs_congestion import (
    clear_gopacs_idcons_market,
    evaluate_dso_congestion_study,
    evaluate_flexible_connection_doe,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "gopacs_congestion.py"
)


# ---------------------------------------------------------------------------
# Architectural & Pure-Stdlib Contract Tests
# ---------------------------------------------------------------------------
def test_module_uses_only_allowed_stdlib_imports_and_no_bare_sum() -> None:
    source = _MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {"__future__", "math", "typing", "collections"}
    imported_roots: set[str] = set()
    bare_sum_calls = 0

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_roots.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_calls += 1

    assert imported_roots.issubset(allowed_imports)
    assert bare_sum_calls == 0


# ---------------------------------------------------------------------------
# GOPACS IDCONS Market Clearing Tests
# ---------------------------------------------------------------------------
def test_gopacs_over_injection_merit_order_optimality_and_zero_imbalance() -> None:
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 10.0,
        "congested_zone_id": "NL-EINDHOVEN-150",
        "mtu_hours": 0.25,
        "max_spread_eur_per_mwh": 100.0,
        "orders": [
            # In-zone BUY orders (highest buy price first: B2=40, B1=25, B3=10)
            {
                "order_id": "B1",
                "zone_id": "NL-EINDHOVEN-150",
                "side": "buy",
                "volume_mw": 6.0,
                "price_eur_per_mwh": 25.0,
                "divisible": True,
            },
            {
                "order_id": "B2",
                "zone_id": "NL-EINDHOVEN-150",
                "side": "buy",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 40.0,
                "divisible": True,
            },
            {
                "order_id": "B3",
                "zone_id": "NL-EINDHOVEN-150",
                "side": "buy",
                "volume_mw": 4.0,
                "price_eur_per_mwh": 10.0,
                "divisible": True,
            },
            # Ineligible in-zone SELL order (worsens over-injection -> ignored)
            {
                "order_id": "IGN_IN_SELL",
                "zone_id": "NL-EINDHOVEN-150",
                "side": "sell",
                "volume_mw": 20.0,
                "price_eur_per_mwh": 1.0,
            },
            # Counter-zone SELL orders (lowest sell price first: S1=50, S2=65, S3=90)
            {
                "order_id": "S2",
                "zone_id": "NL-ROTTERDAM-380",
                "side": "sell",
                "volume_mw": 8.0,
                "price_eur_per_mwh": 65.0,
                "divisible": True,
            },
            {
                "order_id": "S1",
                "zone_id": "NL-UTRECHT-150",
                "side": "sell",
                "volume_mw": 4.0,
                "price_eur_per_mwh": 50.0,
                "divisible": True,
            },
            {
                "order_id": "S3",
                "zone_id": "NL-AMSTERDAM-380",
                "side": "sell",
                "volume_mw": 10.0,
                "price_eur_per_mwh": 90.0,
                "divisible": True,
            },
            # Ineligible counter-zone BUY order (ignored)
            {
                "order_id": "IGN_OUT_BUY",
                "zone_id": "NL-UTRECHT-150",
                "side": "buy",
                "volume_mw": 15.0,
                "price_eur_per_mwh": 200.0,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    # Optimal matching for 10 MW (2.5 MWh at 0.25h MTU):
    # Leg 1: B2 (4 MW @ 40) vs S1 (4 MW @ 50) -> spread 10 EUR/MWh -> 1.0 MWh * 10 = 10 EUR
    # Leg 2: B2 (1 MW @ 40) vs S2 (1 MW @ 65) -> spread 25 EUR/MWh -> 0.25 MWh * 25 = 6.25 EUR
    # Leg 3: B1 (5 MW @ 25) vs S2 (5 MW @ 65) -> spread 40 EUR/MWh -> 1.25 MWh * 40 = 50.0 EUR
    # Total spread cost = 66.25 EUR, weighted avg = 66.25 / 2.5 = 26.5 EUR/MWh
    assert res["matched_volume_mw"] == pytest.approx(10.0, abs=1e-12)
    assert res["matched_in_zone_mw"] == pytest.approx(10.0, abs=1e-12)
    assert res["matched_counter_zone_mw"] == pytest.approx(10.0, abs=1e-12)
    assert abs(res["net_system_imbalance_mw"]) < 1e-12
    assert res["matched_energy_mwh"] == pytest.approx(2.5, abs=1e-12)
    assert res["dso_spread_cost_eur"] == pytest.approx(66.25, abs=1e-12)
    assert res["weighted_avg_spread_eur_per_mwh"] == pytest.approx(26.5, abs=1e-12)
    assert res["unsolved_congestion_mw"] == pytest.approx(0.0, abs=1e-12)
    assert res["art13_curtailment_mwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["congestion_fully_solved_by_market"] is True
    assert res["system_balance_reconciled"] is True
    assert res["all_reconciled"] is True
    assert res["matched_by_counter_zone_mw"] == {
        "NL-ROTTERDAM-380": pytest.approx(6.0, abs=1e-12),
        "NL-UTRECHT-150": pytest.approx(4.0, abs=1e-12),
    }
    assert len(res["matches"]) == 3
    assert [m["spread_eur_per_mwh"] for m in res["matches"]] == [10.0, 25.0, 40.0]


def test_gopacs_over_consumption_and_negative_prices() -> None:
    payload: dict[str, Any] = {
        "congestion_direction": "over_consumption",
        "required_relief_mw": 6.0,
        "congested_zone_id": "NL-WESTLAND-50",
        "mtu_hours": 1.0,
        "orders": [
            # In-zone SELL orders (lowest sell price first: S1=85, S2=110)
            {
                "order_id": "S1",
                "zone_id": "NL-WESTLAND-50",
                "side": "sell",
                "volume_mw": 4.0,
                "price_eur_per_mwh": 85.0,
            },
            {
                "order_id": "S2",
                "zone_id": "NL-WESTLAND-50",
                "side": "sell",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 110.0,
            },
            # Counter-zone BUY orders (highest buy price first: B1=55, B2=-15)
            {
                "order_id": "B1",
                "zone_id": "NL-NOORD-380",
                "side": "buy",
                "volume_mw": 3.0,
                "price_eur_per_mwh": 55.0,
            },
            {
                "order_id": "B2",
                "zone_id": "NL-NOORD-380",
                "side": "buy",
                "volume_mw": 5.0,
                "price_eur_per_mwh": -15.0,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    # Leg 1: S1 (3 MW @ 85) vs B1 (3 MW @ 55) -> spread 30 -> cost 90
    # Leg 2: S1 (1 MW @ 85) vs B2 (1 MW @ -15) -> spread 100 -> cost 100
    # Leg 3: S2 (2 MW @ 110) vs B2 (2 MW @ -15) -> spread 125 -> cost 250
    # Total = 440 EUR over 6 MWh
    assert res["matched_volume_mw"] == pytest.approx(6.0, abs=1e-12)
    assert abs(res["net_system_imbalance_mw"]) < 1e-12
    assert res["dso_spread_cost_eur"] == pytest.approx(440.0, abs=1e-12)
    assert res["weighted_avg_spread_eur_per_mwh"] == pytest.approx(
        440.0 / 6.0, abs=1e-12
    )
    assert res["system_balance_reconciled"] is True
    assert res["all_reconciled"] is True
    assert res["matches"][0]["in_zone_side"] == "sell"
    assert res["matches"][0]["counter_side"] == "buy"


def test_gopacs_natural_crossing_zero_dso_spread() -> None:
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 5.0,
        "congested_zone_id": "ZONE-A",
        "mtu_hours": 0.5,
        "max_spread_eur_per_mwh": 0.0,
        "orders": [
            {
                "order_id": "B1",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 60.0,
            },
            {
                "order_id": "S1",
                "zone_id": "ZONE-B",
                "side": "sell",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 45.0,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    assert res["matched_volume_mw"] == pytest.approx(5.0, abs=1e-12)
    assert res["dso_spread_cost_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res["matches"][0]["raw_spread_eur_per_mwh"] == pytest.approx(
        -15.0, abs=1e-12
    )
    assert res["matches"][0]["spread_eur_per_mwh"] == pytest.approx(0.0, abs=1e-12)
    assert res["all_reconciled"] is True


def test_gopacs_max_spread_cutoff_and_art13_fallback() -> None:
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 10.0,
        "congested_zone_id": "ZONE-A",
        "mtu_hours": 0.25,
        "max_spread_eur_per_mwh": 30.0,
        "art13_compensation_eur_per_mwh": 80.0,
        "orders": [
            {
                "order_id": "B1",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 4.0,
                "price_eur_per_mwh": 30.0,
            },
            {
                "order_id": "B2",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 6.0,
                "price_eur_per_mwh": 10.0,
            },
            {
                "order_id": "S1",
                "zone_id": "ZONE-B",
                "side": "sell",
                "volume_mw": 10.0,
                "price_eur_per_mwh": 55.0,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    # B1 vs S1 spread = 25 <= 30 -> 4 MW (1.0 MWh) matched at 25 EUR/MWh = 25 EUR
    # B2 vs S1 spread = 45 > 30 -> rejected -> 6 MW (1.5 MWh) unsolved -> Art. 13 = 120 EUR
    assert res["matched_volume_mw"] == pytest.approx(4.0, abs=1e-12)
    assert res["matched_energy_mwh"] == pytest.approx(1.0, abs=1e-12)
    assert res["dso_spread_cost_eur"] == pytest.approx(25.0, abs=1e-12)
    assert res["unsolved_congestion_mw"] == pytest.approx(6.0, abs=1e-12)
    assert res["art13_curtailment_mwh"] == pytest.approx(1.5, abs=1e-12)
    assert res["art13_compensation_eur"] == pytest.approx(120.0, abs=1e-12)
    assert res["total_dso_cost_eur"] == pytest.approx(145.0, abs=1e-12)
    assert res["market_relief_share"] == pytest.approx(0.4, abs=1e-12)
    assert res["art13_relief_share"] == pytest.approx(0.6, abs=1e-12)
    assert res["congestion_fully_solved_by_market"] is False
    assert res["all_reconciled"] is True


def test_gopacs_empty_order_book_triggers_full_art13_fallback() -> None:
    res = clear_gopacs_idcons_market(
        {
            "congestion_direction": "over_consumption",
            "required_relief_mw": 8.0,
            "congested_zone_id": "ZONE-A",
            "mtu_hours": 0.25,
            "art13_compensation_eur_per_mwh": 120.0,
            "orders": [],
        }
    )

    assert res["matched_volume_mw"] == 0.0
    assert res["weighted_avg_spread_eur_per_mwh"] == 0.0
    assert res["unsolved_congestion_mw"] == pytest.approx(8.0, abs=1e-12)
    assert res["art13_curtailment_mwh"] == pytest.approx(2.0, abs=1e-12)
    assert res["art13_compensation_eur"] == pytest.approx(240.0, abs=1e-12)
    assert res["system_balance_reconciled"] is True
    assert res["all_reconciled"] is True


def test_gopacs_indivisible_in_zone_filled_across_multiple_counter_orders() -> None:
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 8.0,
        "congested_zone_id": "ZONE-A",
        "mtu_hours": 1.0,
        "orders": [
            {
                "order_id": "B_BLOCK",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 40.0,
                "divisible": False,
            },
            {
                "order_id": "B_DIV",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 4.0,
                "price_eur_per_mwh": 20.0,
                "divisible": True,
            },
            {
                "order_id": "S1",
                "zone_id": "ZONE-B",
                "side": "sell",
                "volume_mw": 3.0,
                "price_eur_per_mwh": 50.0,
                "divisible": True,
            },
            {
                "order_id": "S2",
                "zone_id": "ZONE-C",
                "side": "sell",
                "volume_mw": 6.0,
                "price_eur_per_mwh": 55.0,
                "divisible": True,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    # B_BLOCK (5 MW indivisible) clears completely via S1 (3 MW @ 10) + S2 (2 MW @ 15)
    # Then B_DIV (3 MW) clears via S2 (3 MW @ 35)
    assert res["matched_volume_mw"] == pytest.approx(8.0, abs=1e-12)
    assert res["dso_spread_cost_eur"] == pytest.approx(
        3.0 * 10.0 + 2.0 * 15.0 + 3.0 * 35.0, abs=1e-12
    )
    block_mw = math.fsum(
        m["matched_mw"] for m in res["matches"] if m["in_zone_order_id"] == "B_BLOCK"
    )
    assert block_mw == pytest.approx(5.0, abs=1e-12)
    assert res["indivisible_orders_reconciled"] is True
    assert res["system_balance_reconciled"] is True
    assert res["all_reconciled"] is True


def test_gopacs_indivisible_counter_order_filled_across_indivisible_plus_divisible() -> (
    None
):
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 6.0,
        "congested_zone_id": "ZONE-A",
        "mtu_hours": 1.0,
        "orders": [
            {
                "order_id": "B_BLOCK",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 40.0,
                "divisible": False,
            },
            {
                "order_id": "B_TAIL",
                "zone_id": "ZONE-A",
                "side": "buy",
                "volume_mw": 2.0,
                "price_eur_per_mwh": 30.0,
                "divisible": True,
            },
            {
                "order_id": "S_BLOCK",
                "zone_id": "ZONE-B",
                "side": "sell",
                "volume_mw": 6.0,
                "price_eur_per_mwh": 50.0,
                "divisible": False,
            },
        ],
    }

    res = clear_gopacs_idcons_market(payload)

    # S_BLOCK (6 MW indivisible) cannot fit into B_BLOCK (5 MW) alone,
    # so S_BLOCK is filled atomically by B_BLOCK (5 MW @ 10) + B_TAIL (1 MW @ 20).
    assert res["matched_volume_mw"] == pytest.approx(6.0, abs=1e-12)
    assert res["dso_spread_cost_eur"] == pytest.approx(70.0, abs=1e-12)
    assert res["indivisible_orders_reconciled"] is True
    assert res["system_balance_reconciled"] is True
    assert res["all_reconciled"] is True


def test_gopacs_indivisible_skipped_when_larger_than_required_relief_or_incompatible() -> (
    None
):
    # Case 1: Indivisible block > required_relief_mw is skipped; divisible backup clears
    res_skip = clear_gopacs_idcons_market(
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 4.0,
            "congested_zone_id": "ZONE-A",
            "mtu_hours": 1.0,
            "orders": [
                {
                    "order_id": "B_TOO_BIG",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 5.0,
                    "price_eur_per_mwh": 45.0,
                    "divisible": False,
                },
                {
                    "order_id": "B_BACKUP",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 4.0,
                    "price_eur_per_mwh": 20.0,
                    "divisible": True,
                },
                {
                    "order_id": "S1",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 10.0,
                    "price_eur_per_mwh": 50.0,
                    "divisible": True,
                },
            ],
        }
    )
    assert res_skip["matched_volume_mw"] == pytest.approx(4.0, abs=1e-12)
    assert res_skip["matches"][0]["in_zone_order_id"] == "B_BACKUP"
    assert res_skip["indivisible_orders_reconciled"] is True

    # Case 2: Incompatible indivisible pair (5 MW vs 6 MW) -> 0 MW matched
    res_incompat = clear_gopacs_idcons_market(
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 10.0,
            "congested_zone_id": "ZONE-A",
            "mtu_hours": 1.0,
            "art13_compensation_eur_per_mwh": 50.0,
            "orders": [
                {
                    "order_id": "B5",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 5.0,
                    "price_eur_per_mwh": 40.0,
                    "divisible": False,
                },
                {
                    "order_id": "S6",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 6.0,
                    "price_eur_per_mwh": 50.0,
                    "divisible": False,
                },
            ],
        }
    )
    assert res_incompat["matched_volume_mw"] == 0.0
    assert res_incompat["unsolved_congestion_mw"] == pytest.approx(10.0, abs=1e-12)
    assert res_incompat["art13_compensation_eur"] == pytest.approx(500.0, abs=1e-12)
    assert res_incompat["all_reconciled"] is True

    # Case 3: Indivisible blocked by max_spread on second counter-order leg
    res_cap = clear_gopacs_idcons_market(
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "ZONE-A",
            "mtu_hours": 1.0,
            "max_spread_eur_per_mwh": 15.0,
            "orders": [
                {
                    "order_id": "B5",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 5.0,
                    "price_eur_per_mwh": 40.0,
                    "divisible": False,
                },
                {
                    "order_id": "S_CHEAP",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 3.0,
                    "price_eur_per_mwh": 50.0,
                    "divisible": True,
                },
                {
                    "order_id": "S_EXPENSIVE",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 5.0,
                    "price_eur_per_mwh": 80.0,
                    "divisible": True,
                },
            ],
        }
    )
    assert res_cap["matched_volume_mw"] == 0.0
    assert res_cap["all_reconciled"] is True


def test_gopacs_indivisible_counter_larger_than_relief_and_exhausted_pool_order() -> (
    None
):
    # First iteration clears S_SMALL (divisible, 2 MW) against B_DIV (2 MW).
    # Remaining relief = 3 MW; S_TOO_BIG (5 MW indivisible) must be skipped,
    # while B_BLOCK (3 MW indivisible) clears against S_NEXT (4 MW divisible).
    res = clear_gopacs_idcons_market(
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "ZONE-A",
            "mtu_hours": 1.0,
            "orders": [
                {
                    "order_id": "B_DIV",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 2.0,
                    "price_eur_per_mwh": 50.0,
                    "divisible": True,
                },
                {
                    "order_id": "B_BLOCK",
                    "zone_id": "ZONE-A",
                    "side": "buy",
                    "volume_mw": 3.0,
                    "price_eur_per_mwh": 40.0,
                    "divisible": False,
                },
                {
                    "order_id": "S_SMALL",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 2.0,
                    "price_eur_per_mwh": 55.0,
                    "divisible": True,
                },
                {
                    "order_id": "S_TOO_BIG",
                    "zone_id": "ZONE-B",
                    "side": "sell",
                    "volume_mw": 5.0,
                    "price_eur_per_mwh": 58.0,
                    "divisible": False,
                },
                {
                    "order_id": "S_NEXT",
                    "zone_id": "ZONE-C",
                    "side": "sell",
                    "volume_mw": 4.0,
                    "price_eur_per_mwh": 60.0,
                    "divisible": True,
                },
            ],
        }
    )

    assert res["matched_volume_mw"] == pytest.approx(5.0, abs=1e-12)
    # 2 MW @ (55-50=5) + 3 MW @ (60-40=20) = 10 + 60 = 70 EUR
    assert res["dso_spread_cost_eur"] == pytest.approx(70.0, abs=1e-12)
    assert all(m["counter_order_id"] != "S_TOO_BIG" for m in res["matches"])
    assert res["indivisible_orders_reconciled"] is True
    assert res["all_reconciled"] is True


def test_gopacs_does_not_mutate_input_payload() -> None:
    order = {
        "order_id": "B1",
        "zone_id": "Z1",
        "side": "buy",
        "volume_mw": 5.0,
        "price_eur_per_mwh": 40.0,
    }
    payload: dict[str, Any] = {
        "congestion_direction": "over_injection",
        "required_relief_mw": 5.0,
        "congested_zone_id": "Z1",
        "orders": [
            order,
            {
                "order_id": "S1",
                "zone_id": "Z2",
                "side": "sell",
                "volume_mw": 5.0,
                "price_eur_per_mwh": 50.0,
            },
        ],
    }
    snapshot = dict(order)
    clear_gopacs_idcons_market(payload)
    assert order == snapshot


# ---------------------------------------------------------------------------
# Flexible Connection Agreements (ATR85 / TDTR / DOE) Tests
# ---------------------------------------------------------------------------
def test_doe_atr85_budget_boundary_compliant_and_non_compliant() -> None:
    # 100 hourly steps: ATR85 15% budget = 15.0 hours
    baseline_15 = [100.0] * 15 + [40.0] * 85
    res_ok = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline_15,
            "timestep_hours": 1.0,
            "p_import_limit_kw": 50.0,
            "p_export_limit_kw": 50.0,
            "non_firm_hour_budget_fraction": 0.15,
            "art13_compensation_eur_per_mwh": 100.0,
        }
    )
    assert res_ok["curtailed_steps"] == 15
    assert res_ok["curtailed_hours_fraction"] == pytest.approx(0.15, abs=1e-12)
    assert res_ok["atr85_budget_compliant"] is True
    assert res_ok["atr85_budget_excess_hours"] == 0.0
    assert res_ok["voluntary_curtailed_kwh"] == pytest.approx(750.0, abs=1e-12)
    assert res_ok["involuntary_curtailed_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res_ok["art13_compensation_eur"] == pytest.approx(0.0, abs=1e-12)
    assert res_ok["energy_reconciled"] is True

    # 16 curtailed steps out of 100 -> 16% > 15% (1.0 excess hour -> 50 kWh involuntary)
    baseline_16 = [100.0] * 16 + [40.0] * 84
    res_over = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline_16,
            "timestep_hours": 1.0,
            "p_import_limit_kw": 50.0,
            "p_export_limit_kw": 50.0,
            "non_firm_hour_budget_fraction": 0.15,
            "art13_compensation_eur_per_mwh": 100.0,
        }
    )
    assert res_over["curtailed_steps"] == 16
    assert res_over["curtailed_hours_fraction"] == pytest.approx(0.16, abs=1e-12)
    assert res_over["atr85_budget_compliant"] is False
    assert res_over["atr85_budget_excess_hours"] == pytest.approx(1.0, abs=1e-12)
    assert res_over["voluntary_curtailed_kwh"] == pytest.approx(750.0, abs=1e-12)
    assert res_over["involuntary_curtailed_kwh"] == pytest.approx(50.0, abs=1e-12)
    assert res_over["art13_compensation_eur"] == pytest.approx(5.0, abs=1e-12)
    assert res_over["energy_reconciled"] is True


def test_doe_straddling_budget_step_and_firm_capacity_breach() -> None:
    # 10 hourly steps, 15% budget = 1.5 hours.
    # Steps 0, 1, 2 have baseline export -500 kW, DOE export limit 100 kW,
    # and firm export right p_firm_export_kw = 200 kW:
    # Per curtailed step: total curt = 400 kW; firm breach = 100 kW (involuntary);
    # non-firm curt = 300 kW.
    # Step 0 (h=0..1): 100% within budget -> vol=300, invol=100
    # Step 1 (h=1..2): 50% within budget (0.5h left) -> vol=150, invol=100+150=250
    # Step 2 (h=2..3): 0% within budget -> vol=0, invol=100+300=400
    # Totals: vol = 450 kWh, invol = 750 kWh, total = 1200 kWh
    baseline = [-500.0, -500.0, -500.0] + [0.0] * 7
    res = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline,
            "timestep_hours": 1.0,
            "p_export_limit_kw": 100.0,
            "p_firm_export_kw": 200.0,
            "non_firm_hour_budget_fraction": 0.15,
            "art13_compensation_eur_per_mwh": 80.0,
        }
    )

    assert res["baseline_export_kwh"] == pytest.approx(1500.0, abs=1e-12)
    assert res["delivered_export_kwh"] == pytest.approx(300.0, abs=1e-12)
    assert res["curtailed_export_kwh"] == pytest.approx(1200.0, abs=1e-12)
    assert res["voluntary_curtailed_export_kwh"] == pytest.approx(450.0, abs=1e-12)
    assert res["involuntary_curtailed_export_kwh"] == pytest.approx(750.0, abs=1e-12)
    assert res["art13_compensation_eur"] == pytest.approx(60.0, abs=1e-12)
    assert res["atr85_budget_compliant"] is False
    assert res["atr85_budget_excess_hours"] == pytest.approx(1.5, abs=1e-12)
    assert res["energy_reconciled"] is True
    assert res["delivered_net_kw"][:3] == [-100.0, -100.0, -100.0]


def test_doe_pure_firm_breach_does_not_consume_atr85_non_firm_budget() -> None:
    # 10 hourly steps, 20% ATR85 non-firm budget = 2.0 hours, p_firm_import_kw = 100 kW.
    # Steps 0 & 1: baseline 80 kW -> limit 50 kW (30 kW each = 60 kWh pure firm breach;
    # non_firm_curt == 0 kW, must NOT consume ATR85 non-firm hour budget).
    # Step 2: baseline 150 kW -> limit 100 kW (50 kW non-firm curtailment; 1.0h <= 2.0h
    # budget -> 50 kWh voluntary, 0 kWh involuntary).
    res = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": [80.0, 80.0, 150.0] + [50.0] * 7,
            "p_import_limit_kw": [50.0, 50.0, 100.0] + [200.0] * 7,
            "p_firm_import_kw": 100.0,
            "non_firm_hour_budget_fraction": 0.20,
            "art13_compensation_eur_per_mwh": 100.0,
        }
    )

    assert res["curtailed_steps"] == 3
    assert res["curtailed_hours"] == pytest.approx(3.0, abs=1e-12)
    assert res["total_curtailed_kwh"] == pytest.approx(110.0, abs=1e-12)
    assert res["voluntary_curtailed_kwh"] == pytest.approx(50.0, abs=1e-12)
    assert res["involuntary_curtailed_kwh"] == pytest.approx(60.0, abs=1e-12)
    assert res["art13_compensation_eur"] == pytest.approx(6.0, abs=1e-12)
    assert res["atr85_budget_compliant"] is True
    assert res["atr85_budget_excess_hours"] == pytest.approx(0.0, abs=1e-12)
    assert res["energy_reconciled"] is True


def test_doe_symmetric_p_firm_kw_per_step_tdtr_and_no_timeseries() -> None:
    baseline = [300.0, -400.0, 150.0, -100.0]
    imp_limits = [100.0, 500.0, 200.0, 500.0]
    exp_limits = [500.0, 250.0, 500.0, 500.0]

    res = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline,
            "timestep_hours": 0.5,
            "p_import_limit_kw": imp_limits,
            "p_export_limit_kw": exp_limits,
            "p_firm_kw": 200.0,
            "non_firm_hour_budget_fraction": 0.5,
            "art13_compensation_eur_per_mwh": 100.0,
            "include_timeseries": False,
        }
    )

    # Step 0: imp 300 -> lim 100 (curt 200 kW * 0.5h = 100 kWh; firm breach 100 kW -> 50 kWh invol, 50 kWh vol)
    # Step 1: exp 400 -> lim 250 (curt 150 kW * 0.5h = 75 kWh; firm 200 <= 250 -> 0 breach -> 75 kWh vol)
    assert res["curtailed_import_kwh"] == pytest.approx(100.0, abs=1e-12)
    assert res["curtailed_export_kwh"] == pytest.approx(75.0, abs=1e-12)
    assert res["voluntary_curtailed_kwh"] == pytest.approx(125.0, abs=1e-12)
    assert res["involuntary_curtailed_kwh"] == pytest.approx(50.0, abs=1e-12)
    assert res["art13_compensation_eur"] == pytest.approx(5.0, abs=1e-12)
    assert res["p_firm_import_kw"] == 200.0
    assert res["p_firm_export_kw"] == 200.0
    assert res["atr85_budget_compliant"] is True
    assert res["energy_reconciled"] is True
    assert "delivered_net_kw" not in res


def test_doe_8760h_and_35040_15min_exact_conservation() -> None:
    # 8,760 hourly steps: exactly 1,314 curtailed hours (15.0% exact ATR85 boundary)
    baseline_8760 = [
        -250.0 if i < 1314 else (120.0 if i % 2 == 0 else -80.0) for i in range(8760)
    ]
    res_8760 = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline_8760,
            "timestep_hours": 1.0,
            "p_import_limit_kw": None,
            "p_export_limit_kw": 100.0,
            "non_firm_hour_budget_fraction": 0.15,
            "include_timeseries": False,
        }
    )
    assert res_8760["total_steps"] == 8760
    assert res_8760["total_hours"] == pytest.approx(8760.0, abs=1e-12)
    assert res_8760["curtailed_steps"] == 1314
    assert res_8760["atr85_budget_compliant"] is True
    assert res_8760["atr85_budget_excess_hours"] == 0.0
    assert res_8760["curtailed_export_kwh"] == pytest.approx(1314 * 150.0, abs=1e-9)
    assert res_8760["involuntary_curtailed_kwh"] == pytest.approx(0.0, abs=1e-12)
    assert res_8760["energy_reconciled"] is True

    # 35,040 15-minute MTU steps (8,760h): 5,257 curtailed steps (1 step over 15% = 0.25h excess)
    baseline_35040 = [
        200.0 if i < 5257 else (-150.0 if i % 3 == 0 else 50.0) for i in range(35040)
    ]
    res_35040 = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": baseline_35040,
            "timestep_hours": 0.25,
            "p_import_limit_kw": 120.0,
            "p_export_limit_kw": 160.0,
            "non_firm_hour_budget_fraction": 0.15,
            "art13_compensation_eur_per_mwh": 100.0,
            "include_timeseries": False,
        }
    )
    assert res_35040["total_steps"] == 35040
    assert res_35040["total_hours"] == pytest.approx(8760.0, abs=1e-12)
    assert res_35040["curtailed_steps"] == 5257
    assert res_35040["atr85_budget_compliant"] is False
    assert res_35040["atr85_budget_excess_hours"] == pytest.approx(0.25, abs=1e-12)
    # 1 excess 15-min step of 80 kW curtailment = 20 kWh = 0.02 MWh -> 2.0 EUR Art. 13
    assert res_35040["involuntary_curtailed_kwh"] == pytest.approx(20.0, abs=1e-9)
    assert res_35040["art13_compensation_eur"] == pytest.approx(2.0, abs=1e-9)
    assert res_35040["energy_reconciled"] is True


def test_doe_ieee754_sub_eps_boundary_snapping_reconciles() -> None:
    # 1000.1 + 1000.2 == 2000.3000000000002 (2.27e-13 above 2000.3 in IEEE-754).
    # Without snapping sub-_EPS curtailment to 0.0, 8,760 or 35,040 steps would
    # accumulate > 1e-9 kWh mismatch against voluntary+involuntary == 0.0.
    res_imp_8760 = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": [1000.1 + 1000.2] * 8760,
            "timestep_hours": 1.0,
            "p_import_limit_kw": 2000.3,
            "include_timeseries": False,
        }
    )
    assert res_imp_8760["curtailed_steps"] == 0
    assert res_imp_8760["total_curtailed_kwh"] == 0.0
    assert res_imp_8760["curtailment_split_reconciled"] is True
    assert res_imp_8760["energy_reconciled"] is True

    res_exp_35040 = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": [-(1000.1 + 1000.2)] * 35040,
            "timestep_hours": 0.25,
            "p_export_limit_kw": 2000.3,
            "include_timeseries": False,
        }
    )
    assert res_exp_35040["curtailed_steps"] == 0
    assert res_exp_35040["total_curtailed_kwh"] == 0.0
    assert res_exp_35040["curtailment_split_reconciled"] is True
    assert res_exp_35040["energy_reconciled"] is True

    # Also verify IEEE-754 firm-capacity boundary does not trigger phantom Art. 13 breach
    res_firm = evaluate_flexible_connection_doe(
        {
            "baseline_net_kw": [500.0, -500.0] + [0.0] * 18,
            "timestep_hours": 1.0,
            "p_import_limit_kw": 100.1 + 100.2,
            "p_export_limit_kw": 100.1 + 100.2,
            "p_firm_import_kw": 200.3,
            "p_firm_export_kw": 200.3,
            "non_firm_hour_budget_fraction": 0.15,
            "art13_compensation_eur_per_mwh": 100.0,
            "include_timeseries": False,
        }
    )
    assert res_firm["involuntary_curtailed_kwh"] == 0.0
    assert res_firm["art13_compensation_eur"] == 0.0
    assert res_firm["energy_reconciled"] is True


# ---------------------------------------------------------------------------
# Unified DSO Congestion Management Study Tests
# ---------------------------------------------------------------------------
def test_unified_dso_congestion_study_combines_idcons_and_doe() -> None:
    study_payload: dict[str, Any] = {
        "congested_zone_id": "NL-BRABANT-150",
        "mtu_hours": 0.25,
        "art13_compensation_eur_per_mwh": 100.0,
        "timestep_hours": 1.0,
        "idcons_mtus": [
            {
                "mtu_id": "2026-06-21T12:00Z",
                "congestion_direction": "over_injection",
                "required_relief_mw": 8.0,
                "max_spread_eur_per_mwh": 50.0,
                "orders": [
                    {
                        "order_id": "M1_B1",
                        "zone_id": "NL-BRABANT-150",
                        "side": "buy",
                        "volume_mw": 8.0,
                        "price_eur_per_mwh": 20.0,
                    },
                    {
                        "order_id": "M1_S1",
                        "zone_id": "NL-RANDSTAD-380",
                        "side": "sell",
                        "volume_mw": 8.0,
                        "price_eur_per_mwh": 40.0,
                    },
                ],
            },
            {
                # Omit mtu_id to verify deterministic fallback naming
                "congestion_direction": "over_injection",
                "required_relief_mw": 4.0,
                "max_spread_eur_per_mwh": 50.0,
                "orders": [
                    {
                        "order_id": "M2_B1",
                        "zone_id": "NL-BRABANT-150",
                        "side": "buy",
                        "volume_mw": 2.0,
                        "price_eur_per_mwh": 10.0,
                    },
                    {
                        "order_id": "M2_S1",
                        "zone_id": "NL-RANDSTAD-380",
                        "side": "sell",
                        "volume_mw": 2.0,
                        "price_eur_per_mwh": 50.0,
                    },
                ],
            },
        ],
        "flexible_connections": [
            {
                "site_id": "PV-PARK-01",
                "baseline_net_kw": [-1000.0] * 10 + [-200.0] * 90,
                "p_export_limit_kw": 500.0,
                "non_firm_hour_budget_fraction": 0.15,
            },
            {
                # Exceeds 15% ATR85 budget (20% curtailed)
                "baseline_net_kw": [600.0] * 20 + [100.0] * 80,
                "p_import_limit_kw": 400.0,
                "non_firm_hour_budget_fraction": 0.15,
            },
        ],
    }

    res = evaluate_dso_congestion_study(study_payload)

    # MTU 0: 8 MW * 0.25h = 2.0 MWh matched @ 20 EUR/MWh = 40 EUR
    # MTU 1: 2 MW * 0.25h = 0.5 MWh matched @ 40 EUR/MWh = 20 EUR; 0.5 MWh Art.13 @ 100 = 50 EUR
    # Site 0 (PV-PARK-01): 10h * 500 kW = 5000 kWh = 5.0 MWh voluntary (compliant)
    # Site 1 (site_1): 20h * 200 kW = 4000 kWh = 4.0 MWh (15h=3.0 MWh vol, 5h=1.0 MWh invol -> 100 EUR Art.13)
    assert res["mtu_count"] == 2
    assert res["site_count"] == 2
    assert res["mtu_results"][1]["mtu_id"] == "mtu_1"
    assert res["site_results"][1]["site_id"] == "site_1"
    assert res["total_gopacs_matched_mwh"] == pytest.approx(2.5, abs=1e-12)
    assert res["total_gopacs_unsolved_mwh"] == pytest.approx(0.5, abs=1e-12)
    assert res["total_gopacs_spread_cost_eur"] == pytest.approx(60.0, abs=1e-12)
    assert res["weighted_avg_gopacs_spread_eur_per_mwh"] == pytest.approx(
        24.0, abs=1e-12
    )
    assert res["total_doe_curtailed_mwh"] == pytest.approx(9.0, abs=1e-12)
    assert res["total_doe_voluntary_curtailed_mwh"] == pytest.approx(8.0, abs=1e-12)
    assert res["total_doe_involuntary_curtailed_mwh"] == pytest.approx(1.0, abs=1e-12)
    assert res["total_art13_compensation_eur"] == pytest.approx(150.0, abs=1e-12)
    assert res["total_dso_cost_eur"] == pytest.approx(210.0, abs=1e-12)
    assert res["total_congestion_relieved_mwh"] == pytest.approx(12.0, abs=1e-12)
    assert math.fsum(
        [
            res["market_based_share"],
            res["contractual_flex_share"],
            res["art13_mandatory_share"],
        ]
    ) == pytest.approx(1.0, abs=1e-12)
    assert res["all_sites_atr85_compliant"] is False
    assert res["non_compliant_site_ids"] == ["site_1"]
    assert res["max_abs_system_imbalance_mw"] == 0.0
    assert res["all_reconciled"] is True


def test_unified_study_doe_only_zero_curtailment() -> None:
    res = evaluate_dso_congestion_study(
        {
            "flexible_connections": [
                {
                    "site_id": "IDLE-SITE",
                    "baseline_net_kw": [10.0, -10.0, 0.0, 5.0],
                    "p_import_limit_kw": 50.0,
                    "p_export_limit_kw": 50.0,
                }
            ]
        }
    )
    assert res["mtu_count"] == 0
    assert res["site_count"] == 1
    assert res["total_congestion_relieved_mwh"] == 0.0
    assert res["market_based_share"] == 0.0
    assert res["contractual_flex_share"] == 0.0
    assert res["art13_mandatory_share"] == 0.0
    assert res["all_sites_atr85_compliant"] is True
    assert res["all_reconciled"] is True


# ---------------------------------------------------------------------------
# Adversarial Validation Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_payload",
    [
        "not-a-dict",
        {
            "congestion_direction": "sideways",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 0.0,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": -5.0,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": True,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": math.nan,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": math.inf,
            "congested_zone_id": "Z1",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "   ",
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "max_spread_eur_per_mwh": -1.0,
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "mtu_hours": 0.0,
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "art13_compensation_eur_per_mwh": -10.0,
            "orders": [],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": "not-a-list",
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [
                {
                    "order_id": "DUP",
                    "zone_id": "Z1",
                    "side": "buy",
                    "volume_mw": 1.0,
                    "price_eur_per_mwh": 10.0,
                },
                {
                    "order_id": "DUP",
                    "zone_id": "Z2",
                    "side": "sell",
                    "volume_mw": 1.0,
                    "price_eur_per_mwh": 20.0,
                },
            ],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [
                {
                    "order_id": "O1",
                    "zone_id": "Z1",
                    "side": "hold",
                    "volume_mw": 1.0,
                    "price_eur_per_mwh": 10.0,
                }
            ],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [
                {
                    "order_id": "O1",
                    "zone_id": "Z1",
                    "side": "buy",
                    "volume_mw": 0.0,
                    "price_eur_per_mwh": 10.0,
                }
            ],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [
                {
                    "order_id": "O1",
                    "zone_id": "Z1",
                    "side": "buy",
                    "volume_mw": 1.0,
                    "price_eur_per_mwh": -math.inf,
                }
            ],
        },
        {
            "congestion_direction": "over_injection",
            "required_relief_mw": 5.0,
            "congested_zone_id": "Z1",
            "orders": [
                {
                    "order_id": "O1",
                    "zone_id": "Z1",
                    "side": "buy",
                    "volume_mw": 1.0,
                    "price_eur_per_mwh": 10.0,
                    "divisible": "yes",
                }
            ],
        },
    ],
)
def test_gopacs_market_rejects_invalid_inputs(bad_payload: Any) -> None:
    with pytest.raises(ValueError):
        clear_gopacs_idcons_market(bad_payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"baseline_net_kw": []},
        {"baseline_net_kw": [math.nan]},
        {"baseline_net_kw": [math.inf]},
        {"baseline_net_kw": [True]},
        {"baseline_net_kw": [10.0, 20.0], "timestep_hours": 0.0},
        {"baseline_net_kw": [10.0, 20.0], "p_import_limit_kw": -1.0},
        {"baseline_net_kw": [10.0, 20.0], "p_import_limit_kw": True},
        {"baseline_net_kw": [10.0, 20.0], "p_import_limit_kw": "50"},
        {"baseline_net_kw": [10.0, 20.0], "p_export_limit_kw": [10.0]},
        {"baseline_net_kw": [10.0, 20.0], "p_firm_kw": -5.0},
        {"baseline_net_kw": [10.0, 20.0], "non_firm_hour_budget_fraction": -0.01},
        {"baseline_net_kw": [10.0, 20.0], "non_firm_hour_budget_fraction": 1.05},
        {"baseline_net_kw": [10.0, 20.0], "art13_compensation_eur_per_mwh": -1.0},
        {"baseline_net_kw": [10.0, 20.0], "include_timeseries": 1},
    ],
)
def test_doe_rejects_invalid_inputs(bad_payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        evaluate_flexible_connection_doe(bad_payload)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"idcons_mtus": "bad"},
        {"flexible_connections": "bad"},
        {
            "idcons_mtus": [
                {
                    "mtu_id": "M1",
                    "congestion_direction": "over_injection",
                    "required_relief_mw": 1.0,
                    "congested_zone_id": "Z1",
                    "orders": [],
                },
                {
                    "mtu_id": "M1",
                    "congestion_direction": "over_injection",
                    "required_relief_mw": 1.0,
                    "congested_zone_id": "Z1",
                    "orders": [],
                },
            ]
        },
        {
            "flexible_connections": [
                {"site_id": "S1", "baseline_net_kw": [10.0]},
                {"site_id": "S1", "baseline_net_kw": [20.0]},
            ]
        },
    ],
)
def test_study_rejects_invalid_inputs(bad_payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        evaluate_dso_congestion_study(bad_payload)
