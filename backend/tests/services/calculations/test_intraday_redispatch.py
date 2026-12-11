"""Comprehensive tests for SIDC intraday continuous trading and RT BESS re-dispatch."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
import sys
import time
from typing import Any

import pytest

from app.services.calculations import intraday_redispatch as mod
from app.services.calculations.intraday_redispatch import (
    calculate_intraday_redispatch,
    clear_intraday_order_book,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_base_params(
    horizon: int = 8,
    *,
    dt_hours: float = 1.0,
    with_bess: bool = True,
) -> dict[str, Any]:
    """Construct a clean, well-ordered base scenario for tests."""
    da_demand = [40.0 + 10.0 * (i % 3) for i in range(horizon)]
    da_pv = [20.0 if 2 <= (i % 8) <= 5 else 0.0 for i in range(horizon)]
    id_demand = [d + (8.0 if i % 2 == 0 else -5.0) for i, d in enumerate(da_demand)]
    id_pv = [max(0.0, p - 4.0) for p in da_pv]
    act_demand = [d + (2.0 if i % 3 == 0 else -1.0) for i, d in enumerate(id_demand)]
    act_pv = [max(0.0, p - 1.0) for p in id_pv]

    da_imp = [0.10 + 0.04 * (i % 4) for i in range(horizon)]
    da_exp = [p - 0.02 for p in da_imp]
    id_ask = [p + 0.02 for p in da_imp]
    id_bid = [p - 0.02 for p in da_exp]
    imb_def = [a + 0.08 for a in id_ask]
    imb_surp = [b - 0.06 for b in id_bid]

    params: dict[str, Any] = {
        "da_demand_forecast_kw": da_demand,
        "da_pv_forecast_kw": da_pv,
        "id_demand_forecast_kw": id_demand,
        "id_pv_forecast_kw": id_pv,
        "actual_demand_kw": act_demand,
        "actual_pv_kw": act_pv,
        "da_import_price_eur_per_kwh": da_imp,
        "da_export_price_eur_per_kwh": da_exp,
        "id_ask_price_eur_per_kwh": id_ask,
        "id_bid_price_eur_per_kwh": id_bid,
        "id_liquidity_limit_kw": 100.0,
        "id_fee_eur_per_kwh": 0.002,
        "imb_deficit_price_eur_per_kwh": imb_def,
        "imb_surplus_price_eur_per_kwh": imb_surp,
        "grid_import_limit_kw": 150.0,
        "grid_export_limit_kw": 150.0,
        "dt_hours": dt_hours,
        "voll_eur_per_kwh": 3.0,
    }
    if with_bess:
        params["bess"] = {
            "capacity_kwh": 100.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 90.0,
            "soc_init_kwh": 50.0,
            "degradation_cost_eur_per_kwh": 0.005,
        }
    return params


def _assert_additive_cost_reconciliation(
    result: dict[str, Any], tol: float = 1e-8
) -> None:
    """Assert exact 6-term additive cost decomposition across all 4 benchmarks."""
    for name, bm in result["benchmarks"].items():
        reconstructed = math.fsum(
            [
                bm["da_cost_eur"],
                bm["id_trade_cost_eur"],
                bm["id_fee_eur"],
                bm["brp_imbalance_cost_eur"],
                bm["degradation_cost_eur"],
                bm["voll_cost_eur"],
            ]
        )
        assert abs(bm["total_cost_eur"] - reconstructed) <= tol * max(
            1.0, abs(bm["total_cost_eur"])
        ), f"Cost decomposition mismatch in {name}"

    id_rt = result["benchmarks"]["id_and_rt_redispatch"]
    for key in (
        "total_cost_eur",
        "da_cost_eur",
        "id_trade_cost_eur",
        "id_fee_eur",
        "brp_imbalance_cost_eur",
        "degradation_cost_eur",
        "voll_cost_eur",
    ):
        assert result[key] == id_rt[key]

    # Locked DA cost must match across hold_da, rt_bess, and id_and_rt
    assert (
        result["benchmarks"]["hold_da_baseline"]["da_cost_eur"]
        == result["stage1_day_ahead"]["da_cost_eur"]
    )
    assert (
        result["benchmarks"]["rt_bess_only"]["da_cost_eur"]
        == result["stage1_day_ahead"]["da_cost_eur"]
    )
    assert (
        result["benchmarks"]["id_and_rt_redispatch"]["da_cost_eur"]
        == result["stage1_day_ahead"]["da_cost_eur"]
    )


def _assert_physical_conservation(
    params: dict[str, Any],
    result: dict[str, Any],
    tol: float = 1e-8,
) -> None:
    """Verify per-step Kirchhoff conservation, SoC transition, and complementarity."""
    horizon = result["horizon_steps"]
    dt = result["dt_hours"]
    s1 = result["stage1_day_ahead"]
    s2 = result["stage2_intraday"]
    s3 = result["stage3_realtime"]

    act_d = params["actual_demand_kw"]
    act_pv = params["actual_pv_kw"]
    bess = params.get("bess") or {}
    cap = float(bess.get("capacity_kwh", 0.0))
    soc_min = float(bess.get("soc_min_kwh", 0.0))
    soc_max = float(bess.get("soc_max_kwh", cap))
    p_ch_max = float(bess.get("max_charge_kw", 0.0))
    p_dis_max = float(bess.get("max_discharge_kw", p_ch_max))
    eta_c = float(bess.get("charge_efficiency", 0.95))
    eta_d = float(bess.get("discharge_efficiency", 0.95))

    raw_imp = params.get("grid_import_limit_kw", 1_000_000.0)
    raw_exp = params.get("grid_export_limit_kw", raw_imp)
    g_imp = (
        [float(raw_imp)] * horizon
        if isinstance(raw_imp, (int, float))
        else list(raw_imp)
    )
    g_exp = (
        [float(raw_exp)] * horizon
        if isinstance(raw_exp, (int, float))
        else list(raw_exp)
    )

    assert len(s3["bess_soc_kwh"]) == horizon + 1
    assert s3["max_kirchhoff_residual_kw"] <= tol
    assert s3["max_soc_residual_kwh"] <= tol

    deltas: list[float] = []
    for t in range(horizon):
        p_da = s1["da_position_kw"][t]
        p_buy = s2["id_buy_kw"][t]
        p_sell = s2["id_sell_kw"][t]
        p_comm = s2["committed_position_kw"][t]
        assert p_buy >= 0.0
        assert p_sell >= 0.0
        assert p_buy == 0.0 or p_sell == 0.0
        assert abs(p_comm - (p_da + p_buy - p_sell)) <= tol

        p_phys = s3["net_grid_phys_kw"][t]
        p_up = s3["imbalance_up_kw"][t]
        p_dn = s3["imbalance_dn_kw"][t]
        p_ch = s3["bess_charge_kw"][t]
        p_dis = s3["bess_discharge_kw"][t]
        p_curt = s3["pv_curtailment_kw"][t]
        p_shed = s3["load_shed_kw"][t]

        assert p_up >= 0.0 and p_dn >= 0.0
        assert p_up == 0.0 or p_dn == 0.0
        assert p_ch >= 0.0 and p_dis >= 0.0
        assert p_ch == 0.0 or p_dis == 0.0
        assert p_ch <= p_ch_max + tol
        assert p_dis <= p_dis_max + tol
        assert 0.0 <= p_curt <= act_pv[t] + tol
        assert 0.0 <= p_shed <= act_d[t] + tol
        assert -g_exp[t] - tol <= p_phys <= g_imp[t] + tol

        # Kirchhoff both forms
        lhs = p_comm + p_up - p_dn
        rhs = (act_d[t] - p_shed) - (act_pv[t] - p_curt) + p_ch - p_dis
        assert abs(p_phys - lhs) <= tol
        assert abs(p_phys - rhs) <= tol

        # SoC transition & bounds
        soc_t = s3["bess_soc_kwh"][t]
        soc_next = s3["bess_soc_kwh"][t + 1]
        assert soc_min - tol <= soc_next <= soc_max + tol
        delta_e = (eta_c * p_ch - p_dis / eta_d) * dt
        deltas.append(delta_e)
        assert abs(soc_next - (soc_t + delta_e)) <= tol

    # Cumulative SoC conservation
    assert abs(
        (s3["bess_soc_kwh"][-1] - s3["bess_soc_kwh"][0]) - math.fsum(deltas)
    ) <= tol * max(1.0, cap)


# ---------------------------------------------------------------------------
# 1. Module Purity (Stdlib-Only & Zero Bare sum())
# ---------------------------------------------------------------------------


def test_module_purity_stdlib_only_and_no_bare_sum() -> None:
    """Enforce zero external imports and zero bare sum() calls in production module."""
    source = inspect.getsource(mod)
    tree = ast.parse(source)

    imports: list[str] = []
    bare_sums: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imports.append(node.module)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "sum"
        ):
            bare_sums.append(node.lineno)

    non_stdlib = [
        name for name in imports if name.split(".")[0] not in sys.stdlib_module_names
    ]
    assert non_stdlib == []
    assert bare_sums == []


# ---------------------------------------------------------------------------
# 2. Strict Causal Non-Anticipativity
# ---------------------------------------------------------------------------


def test_strict_causal_non_anticipativity_on_actuals() -> None:
    """Mutating actual demand/PV must leave Stage 1 and Stage 2 bit-identical."""
    params_a = _make_base_params(horizon=12)
    params_b = copy.deepcopy(params_a)
    params_b["actual_demand_kw"] = [(0.0 if i % 2 == 0 else 140.0) for i in range(12)]
    params_b["actual_pv_kw"] = [(120.0 if i % 2 == 0 else 0.0) for i in range(12)]

    res_a = calculate_intraday_redispatch(params_a)
    res_b = calculate_intraday_redispatch(params_b)

    assert res_a["stage1_day_ahead"] == res_b["stage1_day_ahead"]
    assert res_a["stage2_intraday"] == res_b["stage2_intraday"]
    # Stage 3 must react to the mutated actuals
    assert (
        res_a["stage3_realtime"]["net_grid_phys_kw"]
        != res_b["stage3_realtime"]["net_grid_phys_kw"]
    )


def test_strict_causal_non_anticipativity_with_expected_brp_prices() -> None:
    """Mutating realized RT imbalance prices leaves Stage 2 bit-identical when expected prices are given."""
    params_a = _make_base_params(horizon=8)
    params_a["expected_imb_deficit_price_eur_per_kwh"] = [0.25] * 8
    params_a["expected_imb_surplus_price_eur_per_kwh"] = [0.02] * 8

    params_b = copy.deepcopy(params_a)
    params_b["imb_deficit_price_eur_per_kwh"] = [0.95] * 8
    params_b["imb_surplus_price_eur_per_kwh"] = [-0.40] * 8

    res_a = calculate_intraday_redispatch(params_a)
    res_b = calculate_intraday_redispatch(params_b)

    assert res_a["stage1_day_ahead"] == res_b["stage1_day_ahead"]
    assert res_a["stage2_intraday"] == res_b["stage2_intraday"]
    assert res_a["brp_imbalance_cost_eur"] != res_b["brp_imbalance_cost_eur"]


def test_stage1_non_anticipativity_on_id_forecasts() -> None:
    """Mutating Stage 2 ID forecasts must leave Stage 1 bit-identical."""
    params_a = _make_base_params(horizon=6)
    params_b = copy.deepcopy(params_a)
    params_b["id_demand_forecast_kw"] = [95.0] * 6
    params_b["id_pv_forecast_kw"] = [0.0] * 6

    res_a = calculate_intraday_redispatch(params_a)
    res_b = calculate_intraday_redispatch(params_b)

    assert res_a["stage1_day_ahead"] == res_b["stage1_day_ahead"]
    assert (
        res_a["stage2_intraday"]["id_buy_kw"] != res_b["stage2_intraday"]["id_buy_kw"]
    )


# ---------------------------------------------------------------------------
# 3. Multi-Tier Order-Book Clearing & Slippage
# ---------------------------------------------------------------------------


def test_clear_order_book_multi_tier_buy_walk_and_slippage() -> None:
    """Buying walks ascending ask tiers, computes exact VWAP, slippage, fee, and unfilled."""
    res = clear_intraday_order_book(
        {
            "requested_kw": 90.0,
            "dt_hours": 0.25,
            "ask_tiers": [(0.10, 0.0), (0.12, 30.0), (0.16, 40.0), (0.25, 10.0)],
            "bid_tiers": [(0.08, 50.0)],
            "id_fee_eur_per_kwh": 0.004,
            "gate_open": True,
        }
    )
    # Filled = 30 + 40 + 10 = 80 kW; unfilled = 10 kW
    assert math.isclose(res["filled_buy_kw"], 80.0, abs_tol=1e-12)
    assert res["filled_sell_kw"] == 0.0
    assert math.isclose(res["net_filled_kw"], 80.0, abs_tol=1e-12)
    assert math.isclose(res["unfilled_kw"], 10.0, abs_tol=1e-12)
    expected_trade_cost = (30.0 * 0.12 + 40.0 * 0.16 + 10.0 * 0.25) * 0.25
    expected_fee = 80.0 * 0.25 * 0.004
    assert math.isclose(res["trade_cost_eur"], expected_trade_cost, abs_tol=1e-12)
    assert math.isclose(res["fee_eur"], expected_fee, abs_tol=1e-12)
    assert math.isclose(
        res["total_cost_eur"], expected_trade_cost + expected_fee, abs_tol=1e-12
    )
    expected_vwap = expected_trade_cost / (80.0 * 0.25)
    assert math.isclose(res["vwap_eur_per_kwh"], expected_vwap, abs_tol=1e-12)
    # Best positive-volume ask tier is 0.12 (0.10 had zero volume!)
    assert math.isclose(
        res["slippage_eur_per_kwh"], expected_vwap - 0.12, abs_tol=1e-12
    )
    assert len(res["tier_fills"]) == 3


def test_clear_order_book_multi_tier_sell_walk_dict_format() -> None:
    """Selling walks descending bid tiers in dict format with exact negative trade cost."""
    res = clear_intraday_order_book(
        {
            "requested_kw": -50.0,
            "dt_hours": 0.5,
            "ask_tiers": [{"price_eur_per_kwh": 0.20, "volume_kw": 20.0}],
            "bid_tiers": [
                {"price_eur_per_kwh": 0.18, "volume_kw": 0.0},
                {"price_eur_per_kwh": 0.15, "volume_kw": 20.0},
                {"price_eur_per_kwh": 0.11, "volume_kw": 60.0},
            ],
            "id_fee_eur_per_kwh": 0.005,
        }
    )
    assert res["filled_buy_kw"] == 0.0
    assert math.isclose(res["filled_sell_kw"], 50.0, abs_tol=1e-12)
    assert math.isclose(res["net_filled_kw"], -50.0, abs_tol=1e-12)
    assert res["unfilled_kw"] == 0.0
    expected_rev = (20.0 * 0.15 + 30.0 * 0.11) * 0.5
    expected_fee = 50.0 * 0.5 * 0.005
    assert math.isclose(res["trade_cost_eur"], -expected_rev, abs_tol=1e-12)
    assert math.isclose(res["fee_eur"], expected_fee, abs_tol=1e-12)
    assert math.isclose(
        res["total_cost_eur"], -expected_rev + expected_fee, abs_tol=1e-12
    )
    expected_vwap = expected_rev / (50.0 * 0.5)
    assert math.isclose(res["vwap_eur_per_kwh"], expected_vwap, abs_tol=1e-12)
    assert math.isclose(
        res["slippage_eur_per_kwh"], 0.15 - expected_vwap, abs_tol=1e-12
    )
    assert len(res["tier_fills"]) == 2


def test_clear_order_book_gate_closed_zero_and_empty_ladders() -> None:
    """Closed gate, zero request, and empty ladders clear zero volume cleanly."""
    closed = clear_intraday_order_book(
        {
            "requested_kw": 40.0,
            "id_ask_price_eur_per_kwh": 0.12,
            "id_bid_price_eur_per_kwh": 0.10,
            "id_liquidity_limit_kw": 100.0,
            "gate_open": False,
        }
    )
    assert closed["filled_buy_kw"] == 0.0
    assert closed["filled_sell_kw"] == 0.0
    assert closed["unfilled_kw"] == 40.0
    assert closed["vwap_eur_per_kwh"] is None
    assert closed["gate_open"] is False

    zero_req = clear_intraday_order_book(
        {
            "requested_kw": 0.0,
            "id_ask_price_eur_per_kwh": 0.12,
            "id_bid_price_eur_per_kwh": 0.10,
        }
    )
    assert zero_req["filled_buy_kw"] == 0.0
    assert zero_req["unfilled_kw"] == 0.0
    assert zero_req["vwap_eur_per_kwh"] is None

    empty_buy = clear_intraday_order_book({"requested_kw": 25.0})
    assert empty_buy["filled_buy_kw"] == 0.0
    assert empty_buy["unfilled_kw"] == 25.0
    assert empty_buy["vwap_eur_per_kwh"] is None

    empty_sell = clear_intraday_order_book({"requested_kw": -25.0})
    assert empty_sell["filled_sell_kw"] == 0.0
    assert empty_sell["unfilled_kw"] == 25.0
    assert empty_sell["vwap_eur_per_kwh"] is None


def test_clear_order_book_negative_prices() -> None:
    """Negative bid/ask prices settle with exact cash-flow signs."""
    neg_buy = clear_intraday_order_book(
        {
            "requested_kw": 10.0,
            "ask_tiers": [(-0.05, 20.0)],
            "bid_tiers": [(-0.08, 20.0)],
            "id_fee_eur_per_kwh": 0.002,
        }
    )
    assert math.isclose(neg_buy["trade_cost_eur"], -0.50, abs_tol=1e-12)
    assert math.isclose(neg_buy["fee_eur"], 0.02, abs_tol=1e-12)
    assert math.isclose(neg_buy["total_cost_eur"], -0.48, abs_tol=1e-12)

    neg_sell = clear_intraday_order_book(
        {
            "requested_kw": -10.0,
            "ask_tiers": [(-0.05, 20.0)],
            "bid_tiers": [(-0.08, 20.0)],
            "id_fee_eur_per_kwh": 0.002,
        }
    )
    # Selling at -0.08 EUR/kWh costs +0.80 EUR + 0.02 fee
    assert math.isclose(neg_sell["trade_cost_eur"], 0.80, abs_tol=1e-12)
    assert math.isclose(neg_sell["total_cost_eur"], 0.82, abs_tol=1e-12)


# ---------------------------------------------------------------------------
# 4. Gate Closure Masking & Multi-Tier Order Book Inside Full Pipeline
# ---------------------------------------------------------------------------


def test_gate_closure_masking_and_all_closed_equivalence() -> None:
    """Closed gates block all SIDC trades; all-closed equals rt_bess_only."""
    params = _make_base_params(horizon=6)
    params["id_gate_open"] = [True, False, True, False, False, True]
    res = calculate_intraday_redispatch(params)

    s1 = res["stage1_day_ahead"]
    s2 = res["stage2_intraday"]
    assert s2["open_gate_steps"] == 3
    for t, is_open in enumerate(params["id_gate_open"]):
        if not is_open:
            assert s2["id_buy_kw"][t] == 0.0
            assert s2["id_sell_kw"][t] == 0.0
            assert s2["committed_position_kw"][t] == s1["da_position_kw"][t]
            assert s2["id_vwap_eur_per_kwh"][t] is None

    params_closed = copy.deepcopy(params)
    params_closed["id_gate_open"] = [False] * 6
    res_closed = calculate_intraday_redispatch(params_closed)
    assert res_closed["stage2_intraday"]["open_gate_steps"] == 0
    assert res_closed["stage2_intraday"]["total_id_volume_kwh"] == 0.0
    assert math.isclose(
        res_closed["deltas"]["id_rt_vs_rt_bess_savings_eur"], 0.0, abs_tol=1e-12
    )


def test_multi_tier_order_book_selective_clearing_in_pipeline() -> None:
    """Stage 2 clears only tiers cheaper than expected BRP imbalance penalty."""
    params = {
        "da_demand_forecast_kw": [20.0, 20.0],
        "da_pv_forecast_kw": [0.0, 0.0],
        # Step 0: +50 kW demand surprise; Step 1: -15 kW demand drop
        "id_demand_forecast_kw": [70.0, 5.0],
        "id_pv_forecast_kw": [0.0, 0.0],
        "actual_demand_kw": [70.0, 5.0],
        "actual_pv_kw": [0.0, 0.0],
        "da_import_price_eur_per_kwh": [0.10, 0.10],
        "da_export_price_eur_per_kwh": [0.08, 0.08],
        # Step 0 ask tiers: 0.14 (20 kW) profitable vs 0.25 imb_def, 0.30 (50 kW) NOT profitable!
        # Step 1 bid tiers: 0.06 (10 kW) profitable vs 0.03 imb_surp, 0.01 (50 kW) NOT profitable!
        "id_ask_tiers": [
            [(0.14, 20.0), (0.30, 50.0)],
            [(0.14, 20.0)],
        ],
        "id_bid_tiers": [
            [(0.06, 20.0)],
            [(0.06, 10.0), (0.01, 50.0)],
        ],
        "id_fee_eur_per_kwh": 0.005,
        "imb_deficit_price_eur_per_kwh": [0.25, 0.25],
        "imb_surplus_price_eur_per_kwh": [0.03, 0.03],
        "grid_import_limit_kw": 200.0,
        "grid_export_limit_kw": 200.0,
        "bess": None,
    }
    res = calculate_intraday_redispatch(params)
    s2 = res["stage2_intraday"]
    s3 = res["stage3_realtime"]
    # Step 0: buys only 20 kW on tier 1 (0.145 <= 0.25), leaves 30 kW to BRP deficit (cheaper than 0.305)
    assert math.isclose(s2["id_buy_kw"][0], 20.0, abs_tol=1e-12)
    assert math.isclose(s3["imbalance_up_kw"][0], 30.0, abs_tol=1e-12)
    # Step 1: sells only 10 kW on tier 1 (0.055 >= 0.03), leaves 5 kW to BRP surplus (better than 0.005)
    assert math.isclose(s2["id_sell_kw"][1], 10.0, abs_tol=1e-12)
    assert math.isclose(s3["imbalance_dn_kw"][1], 5.0, abs_tol=1e-12)
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


# ---------------------------------------------------------------------------
# 5. Analytical Arbitrage, User-Provided DA, Negative Prices, Curtailment & VoLL
# ---------------------------------------------------------------------------


def test_exact_two_step_da_arbitrage_and_zero_regret() -> None:
    """Zero forecast error yields exact analytical arbitrage and zero information regret."""
    params = {
        "da_demand_forecast_kw": [0.0, 20.0],
        "da_pv_forecast_kw": [0.0, 0.0],
        "id_demand_forecast_kw": [0.0, 20.0],
        "id_pv_forecast_kw": [0.0, 0.0],
        "actual_demand_kw": [0.0, 20.0],
        "actual_pv_kw": [0.0, 0.0],
        "da_import_price_eur_per_kwh": [0.05, 0.30],
        "da_export_price_eur_per_kwh": [0.05, 0.30],
        "id_ask_price_eur_per_kwh": [0.07, 0.32],
        "id_bid_price_eur_per_kwh": [0.03, 0.28],
        "id_fee_eur_per_kwh": 0.005,
        "imb_deficit_price_eur_per_kwh": [0.15, 0.45],
        "imb_surplus_price_eur_per_kwh": [0.01, 0.15],
        "bess": {
            "capacity_kwh": 40.0,
            "max_charge_kw": 20.0,
            "max_discharge_kw": 20.0,
            "charge_efficiency": 0.90,
            "discharge_efficiency": 0.90,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 40.0,
            "soc_init_kwh": 0.0,
            "degradation_cost_eur_per_kwh": 0.0,
        },
    }
    res = calculate_intraday_redispatch(params)
    s1 = res["stage1_day_ahead"]
    # Optimal: charge full 20 kW at t=0 -> 18 kWh stored; discharge 18*0.9=16.2 kW at t=1!
    assert math.isclose(s1["da_planned_charge_kw"][0], 20.0, abs_tol=1e-9)
    assert math.isclose(s1["da_planned_discharge_kw"][1], 16.2, abs_tol=1e-9)
    expected_cost = 20.0 * 0.05 + (20.0 - 16.2) * 0.30
    assert math.isclose(res["total_cost_eur"], expected_cost, abs_tol=1e-9)
    assert res["stage2_intraday"]["total_id_volume_kwh"] == 0.0
    assert math.isclose(res["deltas"]["information_regret_eur"], 0.0, abs_tol=1e-9)
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_user_provided_da_position_with_and_without_bess_schedule() -> None:
    """User-locked DA positions work both with idle DA BESS and explicit DA BESS."""
    params = _make_base_params(horizon=4)
    params["da_position_kw"] = [30.0, 20.0, 10.0, 40.0]
    res_idle = calculate_intraday_redispatch(params)
    assert res_idle["stage1_day_ahead"]["source"] == "provided"
    assert res_idle["stage1_day_ahead"]["da_planned_charge_kw"] == [0.0, 0.0, 0.0, 0.0]
    assert res_idle["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-9
    _assert_additive_cost_reconciliation(res_idle)
    _assert_physical_conservation(params, res_idle)

    params_bess = copy.deepcopy(params)
    params_bess["da_bess_charge_kw"] = [10.0, 0.0, 10.0, 0.0]
    params_bess["da_bess_discharge_kw"] = [0.0, 10.0, 0.0, 10.0]
    res_bess = calculate_intraday_redispatch(params_bess)
    assert res_bess["stage1_day_ahead"]["da_planned_charge_kw"] == [
        10.0,
        0.0,
        10.0,
        0.0,
    ]
    assert res_bess["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-9
    _assert_additive_cost_reconciliation(res_bess)
    _assert_physical_conservation(params_bess, res_bess)


def test_out_of_bounds_provided_da_position_retrades_back_inside_grid_caps() -> None:
    """User-provided da_position_kw outside grid limits is unwound cleanly in Stage 2."""
    params = _make_base_params(horizon=2, with_bess=False)
    params["grid_import_limit_kw"] = 50.0
    params["grid_export_limit_kw"] = 50.0
    params["id_liquidity_limit_kw"] = 200.0
    params["da_position_kw"] = [120.0, -110.0]
    res = calculate_intraday_redispatch(params)
    # Step 0 should sell back down from 120; Step 1 should buy back up from -110
    assert res["stage2_intraday"]["id_sell_kw"][0] > 0.0
    assert res["stage2_intraday"]["id_buy_kw"][1] > 0.0
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_negative_prices_curtailment_and_bess_charging() -> None:
    """Negative DA/ID/imbalance prices trigger PV curtailment and negative-price BESS charging."""
    params = {
        "da_demand_forecast_kw": [10.0, 10.0, 30.0, 30.0],
        "da_pv_forecast_kw": [60.0, 60.0, 0.0, 0.0],
        "id_demand_forecast_kw": [10.0, 12.0, 35.0, 28.0],
        "id_pv_forecast_kw": [65.0, 55.0, 0.0, 0.0],
        "actual_demand_kw": [10.0, 15.0, 35.0, 25.0],
        "actual_pv_kw": [70.0, 50.0, 0.0, 0.0],
        "da_import_price_eur_per_kwh": [-0.05, -0.02, 0.25, 0.25],
        "da_export_price_eur_per_kwh": [-0.08, -0.05, 0.20, 0.20],
        "id_ask_price_eur_per_kwh": [-0.03, 0.00, 0.28, 0.28],
        "id_bid_price_eur_per_kwh": [-0.10, -0.07, 0.18, 0.18],
        "id_fee_eur_per_kwh": 0.002,
        "imb_deficit_price_eur_per_kwh": [0.02, 0.05, 0.40, 0.40],
        "imb_surplus_price_eur_per_kwh": [-0.15, -0.12, 0.08, 0.08],
        "grid_import_limit_kw": 80.0,
        "grid_export_limit_kw": 80.0,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "charge_efficiency": 0.92,
            "discharge_efficiency": 0.92,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 100.0,
            "soc_init_kwh": 10.0,
            "degradation_cost_eur_per_kwh": 0.0,
        },
    }
    res = calculate_intraday_redispatch(params)
    # At t=0 with negative import price -0.05, DA curtails PV and charges BESS to earn negative import price!
    assert res["stage1_day_ahead"]["da_planned_curtailment_kw"][0] > 0.0
    assert res["stage1_day_ahead"]["da_planned_charge_kw"][0] > 0.0
    assert (
        res["benchmarks"]["perfect_foresight_oracle"]["total_imbalance_volume_kwh"]
        == 0.0
    )
    assert res["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-7
    assert res["deltas"]["information_regret_eur"] >= -1e-7
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_single_price_brp_crossing_id_book_is_handled_cleanly() -> None:
    """Single-price BRP (surplus == deficit) crossing ID spread stays valid and conservative."""
    params = _make_base_params(horizon=6)
    del params["imb_surplus_price_eur_per_kwh"]
    # Single imbalance price above ID ask at some steps, below ID bid at others
    params["imb_deficit_price_eur_per_kwh"] = [0.30, 0.02, 0.25, 0.01, 0.22, 0.05]
    res = calculate_intraday_redispatch(params)
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_tight_grid_limits_load_shedding_voll_and_pcc_clamping() -> None:
    """Tight import cap triggers VoLL shedding; tight export cap clamps Hold-DA BESS."""
    params = {
        "da_demand_forecast_kw": [60.0, 20.0],
        "da_pv_forecast_kw": [0.0, 0.0],
        "id_demand_forecast_kw": [90.0, 0.0],
        "id_pv_forecast_kw": [0.0, 30.0],
        "actual_demand_kw": [95.0, 0.0],
        "actual_pv_kw": [0.0, 40.0],
        "da_import_price_eur_per_kwh": [0.10, 0.30],
        "da_export_price_eur_per_kwh": [0.08, 0.28],
        "id_ask_price_eur_per_kwh": [0.12, 0.32],
        "id_bid_price_eur_per_kwh": [0.06, 0.26],
        "imb_deficit_price_eur_per_kwh": [0.20, 0.45],
        "imb_surplus_price_eur_per_kwh": [0.02, 0.15],
        "grid_import_limit_kw": [50.0, 50.0],
        "grid_export_limit_kw": [20.0, 20.0],
        "voll_eur_per_kwh": 5.0,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "charge_efficiency": 1.0,
            "discharge_efficiency": 1.0,
            "soc_min_kwh": 0.0,
            "soc_max_kwh": 100.0,
            "soc_init_kwh": 40.0,
        },
    }
    res = calculate_intraday_redispatch(params)
    # At t=0: actual_demand=95, max grid import=50, max BESS discharge=40 -> must shed >= 5 kW!
    assert res["stage3_realtime"]["load_shed_kw"][0] >= 5.0 - 1e-9
    assert res["voll_cost_eur"] >= 25.0 - 1e-9
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_benchmark_dominance_with_accurate_id_forecast() -> None:
    """Accurate ID forecast yields strict 4-way ordering: oracle <= id+rt < rt_bess < hold_da."""
    params = _make_base_params(horizon=16)
    # Large DA forecast error resolved accurately at ID gate closure
    params["da_demand_forecast_kw"] = [30.0] * 16
    params["da_pv_forecast_kw"] = [10.0] * 16
    params["id_demand_forecast_kw"] = [70.0 if i % 2 == 0 else 10.0 for i in range(16)]
    params["id_pv_forecast_kw"] = [0.0 if i % 2 == 0 else 35.0 for i in range(16)]
    params["actual_demand_kw"] = list(params["id_demand_forecast_kw"])
    params["actual_pv_kw"] = list(params["id_pv_forecast_kw"])

    res = calculate_intraday_redispatch(params)
    bm = res["benchmarks"]
    assert (
        bm["perfect_foresight_oracle"]["total_cost_eur"]
        <= bm["id_and_rt_redispatch"]["total_cost_eur"] + 1e-8
    )
    assert (
        bm["id_and_rt_redispatch"]["total_cost_eur"]
        < bm["rt_bess_only"]["total_cost_eur"]
    )
    assert (
        bm["rt_bess_only"]["total_cost_eur"] < bm["hold_da_baseline"]["total_cost_eur"]
    )
    assert res["deltas"]["id_rt_vs_rt_bess_savings_eur"] > 0.0
    assert res["deltas"]["imbalance_volume_reduction_vs_rt_bess_kwh"] > 0.0
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)


def test_terminal_soc_bounds_and_cyclic_soc() -> None:
    """Explicit terminal SoC bounds and cyclic SoC are respected across all stages."""
    params = _make_base_params(horizon=8)
    params["bess"]["terminal_soc_min_kwh"] = 70.0
    params["bess"]["terminal_soc_max_kwh"] = 80.0
    res = calculate_intraday_redispatch(params)
    assert 70.0 - 1e-9 <= res["stage3_realtime"]["bess_soc_kwh"][-1] <= 80.0 + 1e-9
    assert (
        70.0 - 1e-9
        <= res["benchmarks"]["perfect_foresight_oracle"]["final_soc_kwh"]
        <= 80.0 + 1e-9
    )
    _assert_additive_cost_reconciliation(res)
    _assert_physical_conservation(params, res)

    params_cyc = _make_base_params(horizon=8)
    params_cyc["bess"]["enforce_cyclic_soc"] = True
    res_cyc = calculate_intraday_redispatch(params_cyc)
    assert math.isclose(
        res_cyc["stage3_realtime"]["bess_soc_kwh"][-1], 50.0, abs_tol=1e-9
    )
    assert math.isclose(
        res_cyc["benchmarks"]["perfect_foresight_oracle"]["final_soc_kwh"],
        50.0,
        abs_tol=1e-9,
    )


# ---------------------------------------------------------------------------
# 6. 240 Randomized Fuzz Trials
# ---------------------------------------------------------------------------


def test_randomized_fuzz_240_trials_conservation_and_dominance() -> None:
    """240 randomized trials verifying conservation, dominance, and additive accounting."""
    rng = random.Random(2562026)

    for trial in range(240):
        horizon = rng.randint(1, 24)
        dt = rng.choice([0.25, 0.5, 1.0])
        da_d = [rng.uniform(0.0, 120.0) for _ in range(horizon)]
        da_pv = [rng.uniform(0.0, 100.0) for _ in range(horizon)]
        id_d = [max(0.0, d + rng.uniform(-35.0, 35.0)) for d in da_d]
        id_pv = [max(0.0, p + rng.uniform(-30.0, 30.0)) for p in da_pv]
        act_d = [max(0.0, d + rng.uniform(-20.0, 20.0)) for d in id_d]
        act_pv = [max(0.0, p + rng.uniform(-20.0, 20.0)) for p in id_pv]

        allow_neg = trial % 3 == 0
        lo_p = -0.15 if allow_neg else 0.02
        da_imp = [rng.uniform(lo_p, 0.35) for _ in range(horizon)]
        da_exp = [p - rng.uniform(0.0, 0.04) for p in da_imp]
        id_fee = rng.uniform(0.0, 0.01)

        # Keep standard market hierarchy so perfect-foresight lower bound holds strictly
        id_ask_1 = [p + rng.uniform(0.005, 0.04) for p in da_imp]
        id_bid_1 = [p - rng.uniform(0.005, 0.04) for p in da_exp]
        imb_def = [a + id_fee + rng.uniform(0.01, 0.15) for a in id_ask_1]
        imb_surp = [b - id_fee - rng.uniform(0.01, 0.12) for b in id_bid_1]

        g_imp = rng.uniform(35.0, 180.0)
        g_exp = rng.uniform(35.0, 180.0)

        use_bess = trial % 8 != 0
        bess: dict[str, Any] | None
        if use_bess:
            cap = rng.uniform(20.0, 250.0)
            soc_min = cap * rng.uniform(0.0, 0.2)
            soc_max = cap * rng.uniform(0.8, 1.0)
            soc_init = rng.uniform(soc_min, soc_max)
            bess = {
                "capacity_kwh": cap,
                "max_charge_kw": rng.uniform(10.0, 80.0),
                "max_discharge_kw": rng.uniform(10.0, 80.0),
                "charge_efficiency": rng.uniform(0.82, 1.0),
                "discharge_efficiency": rng.uniform(0.82, 1.0),
                "soc_min_kwh": soc_min,
                "soc_max_kwh": soc_max,
                "soc_init_kwh": soc_init,
                "enforce_cyclic_soc": (trial % 5 == 0),
                "degradation_cost_eur_per_kwh": rng.choice([0.0, 0.003, 0.015]),
            }
        else:
            bess = None

        params: dict[str, Any] = {
            "da_demand_forecast_kw": da_d,
            "da_pv_forecast_kw": da_pv,
            "id_demand_forecast_kw": id_d,
            "id_pv_forecast_kw": id_pv,
            "actual_demand_kw": act_d,
            "actual_pv_kw": act_pv,
            "da_import_price_eur_per_kwh": da_imp,
            "da_export_price_eur_per_kwh": da_exp,
            "id_fee_eur_per_kwh": id_fee,
            "imb_deficit_price_eur_per_kwh": imb_def,
            "imb_surplus_price_eur_per_kwh": imb_surp,
            "id_gate_open": [rng.random() > 0.2 for _ in range(horizon)],
            "grid_import_limit_kw": g_imp,
            "grid_export_limit_kw": g_exp,
            "dt_hours": dt,
            "voll_eur_per_kwh": rng.uniform(2.0, 10.0),
            "bess": bess,
        }

        if trial % 2 == 0:
            params["id_ask_tiers"] = [
                [
                    (id_ask_1[t], rng.uniform(5.0, 40.0)),
                    (id_ask_1[t] + rng.uniform(0.01, 0.05), rng.uniform(10.0, 80.0)),
                ]
                for t in range(horizon)
            ]
            params["id_bid_tiers"] = [
                [
                    (id_bid_1[t], rng.uniform(5.0, 40.0)),
                    (id_bid_1[t] - rng.uniform(0.01, 0.05), rng.uniform(10.0, 80.0)),
                ]
                for t in range(horizon)
            ]
        else:
            params["id_ask_price_eur_per_kwh"] = id_ask_1
            params["id_bid_price_eur_per_kwh"] = id_bid_1
            params["id_liquidity_limit_kw"] = rng.uniform(10.0, 120.0)

        res = calculate_intraday_redispatch(params)
        _assert_additive_cost_reconciliation(res, tol=1e-7)
        _assert_physical_conservation(params, res, tol=1e-7)

        # RT BESS recourse cannot be worse than Hold-DA when Hold-DA wasn't forced off cyclic terminal SoC
        if not (use_bess and bess is not None and bess["enforce_cyclic_soc"]):
            assert res["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-6
        assert res["deltas"]["information_regret_eur"] >= -1e-6


# ---------------------------------------------------------------------------
# 7. Full-Year 8,760h & 35,040-Step (50 MW / 200 MWh, 15-min MTU) Zero-Drift Runs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("steps", "dt_hours", "scale_kw", "cap_kwh"),
    [
        (8760, 1.0, 1_000.0, 4_000.0),
        (35040, 0.25, 50_000.0, 200_000.0),
    ],
)
def test_full_year_zero_drift_conservation(
    steps: int,
    dt_hours: float,
    scale_kw: float,
    cap_kwh: float,
) -> None:
    """Verify 8,760h and 35,040-step (50 MW / 200 MWh) runs have zero drift and valid dominance."""
    steps_per_day = round(24.0 / dt_hours)
    da_d = [
        0.6 * scale_kw + 0.2 * scale_kw * math.sin(2.0 * math.pi * i / steps_per_day)
        for i in range(steps)
    ]
    da_pv = [
        max(
            0.0,
            0.5
            * scale_kw
            * math.sin(
                2.0
                * math.pi
                * ((i % steps_per_day) - 0.25 * steps_per_day)
                / (0.5 * steps_per_day)
            ),
        )
        for i in range(steps)
    ]
    id_d = [d * 1.02 for d in da_d]
    id_pv = [p * 0.96 for p in da_pv]
    act_d = [d * 1.03 for d in da_d]
    act_pv = [p * 0.94 for p in da_pv]

    da_imp = [
        0.12 + 0.08 * math.sin(2.0 * math.pi * i / steps_per_day) for i in range(steps)
    ]
    da_exp = [p - 0.02 for p in da_imp]
    id_ask = [p + 0.02 for p in da_imp]
    id_bid = [p - 0.02 for p in da_exp]
    imb_def = [a + 0.08 for a in id_ask]
    imb_surp = [b - 0.06 for b in id_bid]

    res = calculate_intraday_redispatch(
        {
            "da_demand_forecast_kw": da_d,
            "da_pv_forecast_kw": da_pv,
            "id_demand_forecast_kw": id_d,
            "id_pv_forecast_kw": id_pv,
            "actual_demand_kw": act_d,
            "actual_pv_kw": act_pv,
            "da_import_price_eur_per_kwh": da_imp,
            "da_export_price_eur_per_kwh": da_exp,
            "id_ask_price_eur_per_kwh": id_ask,
            "id_bid_price_eur_per_kwh": id_bid,
            "id_fee_eur_per_kwh": 0.001,
            "imb_deficit_price_eur_per_kwh": imb_def,
            "imb_surplus_price_eur_per_kwh": imb_surp,
            "grid_import_limit_kw": 1.6 * scale_kw,
            "grid_export_limit_kw": 1.6 * scale_kw,
            "dt_hours": dt_hours,
            "bess": {
                "capacity_kwh": cap_kwh,
                "max_charge_kw": scale_kw,
                "max_discharge_kw": scale_kw,
                "charge_efficiency": 0.94,
                "discharge_efficiency": 0.94,
                "soc_min_kwh": 0.1 * cap_kwh,
                "soc_max_kwh": 0.9 * cap_kwh,
                "soc_init_kwh": 0.5 * cap_kwh,
                "enforce_cyclic_soc": True,
                "degradation_cost_eur_per_kwh": 0.005,
            },
        }
    )

    rt = res["stage3_realtime"]
    assert res["horizon_steps"] == steps
    assert rt["max_kirchhoff_residual_kw"] <= 1e-8
    assert rt["max_soc_residual_kwh"] <= 1e-8
    assert math.isclose(rt["bess_soc_kwh"][-1], 0.5 * cap_kwh, abs_tol=1e-7)

    # Cumulative SoC conservation over the entire year
    deltas = [
        (0.94 * rt["bess_charge_kw"][t] - rt["bess_discharge_kw"][t] / 0.94) * dt_hours
        for t in range(steps)
    ]
    assert (
        abs((rt["bess_soc_kwh"][-1] - rt["bess_soc_kwh"][0]) - math.fsum(deltas))
        <= 1e-6
    )

    bm = res["benchmarks"]
    assert (
        bm["perfect_foresight_oracle"]["total_cost_eur"]
        <= bm["id_and_rt_redispatch"]["total_cost_eur"]
    )
    assert (
        bm["id_and_rt_redispatch"]["total_cost_eur"]
        < bm["rt_bess_only"]["total_cost_eur"]
    )
    assert (
        bm["rt_bess_only"]["total_cost_eur"] <= bm["hold_da_baseline"]["total_cost_eur"]
    )
    _assert_additive_cost_reconciliation(res, tol=1e-7)


# ---------------------------------------------------------------------------
# 8. Caller Immutability & Exhaustive Input Validation
# ---------------------------------------------------------------------------


def test_caller_immutability() -> None:
    """Neither public function mutates caller-supplied dicts or nested sequences."""
    ob_params: dict[str, Any] = {
        "requested_kw": 35.0,
        "ask_tiers": [(0.12, 20.0), (0.15, 30.0)],
        "bid_tiers": [(0.10, 20.0)],
    }
    ob_snapshot = copy.deepcopy(ob_params)
    clear_intraday_order_book(ob_params)
    assert ob_params == ob_snapshot

    pipe_params = _make_base_params(horizon=6)
    pipe_snapshot = copy.deepcopy(pipe_params)
    calculate_intraday_redispatch(pipe_params)
    assert pipe_params == pipe_snapshot


@pytest.mark.parametrize(
    "bad_val", [math.nan, math.inf, -math.inf, True, False, "10.0", None]
)
def test_validation_rejects_nan_inf_bool_and_non_numeric(bad_val: Any) -> None:
    """Exhaustively reject NaN, +/-Inf, bool, string, and None in numeric inputs."""
    with pytest.raises(ValueError):
        clear_intraday_order_book({"requested_kw": bad_val})

    params = _make_base_params(horizon=4)
    params["da_demand_forecast_kw"][1] = bad_val
    with pytest.raises(ValueError):
        calculate_intraday_redispatch(params)


def test_validation_order_book_errors() -> None:
    """Validate all order-book error conditions."""
    with pytest.raises(ValueError, match="mapping"):
        clear_intraday_order_book(["not", "a", "dict"])  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="requested_kw"):
        clear_intraday_order_book({})

    with pytest.raises(ValueError, match="bool"):
        clear_intraday_order_book({"requested_kw": 10.0, "gate_open": 1})

    with pytest.raises(ValueError, match="dt_hours"):
        clear_intraday_order_book({"requested_kw": 10.0, "dt_hours": 0.0})

    with pytest.raises(ValueError, match="id_fee"):
        clear_intraday_order_book({"requested_kw": 10.0, "id_fee_eur_per_kwh": -0.01})

    with pytest.raises(ValueError, match="non-decreasing"):
        clear_intraday_order_book(
            {"requested_kw": 10.0, "ask_tiers": [(0.15, 10.0), (0.12, 10.0)]}
        )

    with pytest.raises(ValueError, match="non-increasing"):
        clear_intraday_order_book(
            {"requested_kw": -10.0, "bid_tiers": [(0.10, 10.0), (0.12, 10.0)]}
        )

    with pytest.raises(ValueError, match="crossed"):
        clear_intraday_order_book(
            {
                "requested_kw": 10.0,
                "ask_tiers": [(0.10, 10.0)],
                "bid_tiers": [(0.12, 10.0)],
            }
        )

    with pytest.raises(ValueError, match="sequence"):
        clear_intraday_order_book({"requested_kw": 10.0, "ask_tiers": "bad"})

    with pytest.raises(ValueError, match="price_eur_per_kwh"):
        clear_intraday_order_book({"requested_kw": 10.0, "ask_tiers": [{"price": 0.1}]})

    with pytest.raises(ValueError, match="pair"):
        clear_intraday_order_book(
            {"requested_kw": 10.0, "ask_tiers": [(0.1, 10.0, 1.0)]}
        )


def test_validation_pipeline_errors() -> None:
    """Validate shape mismatches, bounds, price ordering, BESS, and infeasibility checks."""
    with pytest.raises(ValueError, match="mapping"):
        calculate_intraday_redispatch("bad")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Missing required"):
        calculate_intraday_redispatch({})

    # Empty series
    p = _make_base_params(horizon=4)
    p["da_demand_forecast_kw"] = []
    with pytest.raises(ValueError, match="non-empty"):
        calculate_intraday_redispatch(p)

    # Non-sequence series
    p = _make_base_params(horizon=4)
    p["da_demand_forecast_kw"] = "1234"
    with pytest.raises(ValueError, match="sequence"):
        calculate_intraday_redispatch(p)

    # Mismatched lengths
    p = _make_base_params(horizon=4)
    p["actual_pv_kw"] = [0.0, 0.0]
    with pytest.raises(ValueError, match="length"):
        calculate_intraday_redispatch(p)

    # Negative demand
    p = _make_base_params(horizon=4)
    p["actual_demand_kw"][0] = -1.0
    with pytest.raises(ValueError, match=">="):
        calculate_intraday_redispatch(p)

    # DA export > DA import
    p = _make_base_params(horizon=4)
    p["da_export_price_eur_per_kwh"][0] = p["da_import_price_eur_per_kwh"][0] + 0.05
    with pytest.raises(ValueError, match="exceeds"):
        calculate_intraday_redispatch(p)

    # Imbalance surplus > deficit
    p = _make_base_params(horizon=4)
    p["imb_surplus_price_eur_per_kwh"][1] = p["imb_deficit_price_eur_per_kwh"][1] + 0.05
    with pytest.raises(ValueError, match="exceeds"):
        calculate_intraday_redispatch(p)

    # Expected imbalance surplus > deficit
    p = _make_base_params(horizon=4)
    p["expected_imb_deficit_price_eur_per_kwh"] = [0.10] * 4
    p["expected_imb_surplus_price_eur_per_kwh"] = [0.20] * 4
    with pytest.raises(ValueError, match="exceeds"):
        calculate_intraday_redispatch(p)

    # Missing ask/bid prices when tiers omitted
    p = _make_base_params(horizon=4)
    del p["id_ask_price_eur_per_kwh"]
    with pytest.raises(ValueError, match="id_ask"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    del p["id_bid_price_eur_per_kwh"]
    with pytest.raises(ValueError, match="id_bid"):
        calculate_intraday_redispatch(p)

    # Bad id_gate_open type / length
    p = _make_base_params(horizon=4)
    p["id_gate_open"] = "True"
    with pytest.raises(ValueError, match="sequence"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["id_gate_open"] = [True, False]
    with pytest.raises(ValueError, match="length"):
        calculate_intraday_redispatch(p)

    # Bad id_ask_tiers / id_bid_tiers shape
    p = _make_base_params(horizon=4)
    p["id_ask_tiers"] = "bad"
    with pytest.raises(ValueError, match="sequence"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["id_ask_tiers"] = [[(0.1, 10.0)]]
    with pytest.raises(ValueError, match="length"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["id_bid_tiers"] = "bad"
    with pytest.raises(ValueError, match="sequence"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["id_bid_tiers"] = [[(0.1, 10.0)]]
    with pytest.raises(ValueError, match="length"):
        calculate_intraday_redispatch(p)

    # Bad bess mapping & cyclic + explicit terminal conflict
    p = _make_base_params(horizon=4)
    p["bess"] = "bad"
    with pytest.raises(ValueError, match="mapping"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["bess"]["enforce_cyclic_soc"] = True
    p["bess"]["terminal_soc_min_kwh"] = 40.0
    with pytest.raises(ValueError, match="enforce_cyclic_soc"):
        calculate_intraday_redispatch(p)

    # Provided da_position_kw validation errors
    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["da_bess_charge_kw"] = [0.0] * 4
    with pytest.raises(ValueError, match="together"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["bess"]["terminal_soc_min_kwh"] = 80.0
    with pytest.raises(ValueError, match="da_bess_charge_kw"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["da_bess_charge_kw"] = [50.0, 0.0, 0.0, 0.0]
    p["da_bess_discharge_kw"] = [0.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="max_charge_kw"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["da_bess_charge_kw"] = [0.0, 0.0, 0.0, 0.0]
    p["da_bess_discharge_kw"] = [50.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="max_discharge_kw"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["da_bess_charge_kw"] = [5.0, 0.0, 0.0, 0.0]
    p["da_bess_discharge_kw"] = [5.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="both be positive"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["da_bess_charge_kw"] = [40.0, 40.0, 0.0, 0.0]
    p["da_bess_discharge_kw"] = [0.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="SoC bounds"):
        calculate_intraday_redispatch(p)

    p = _make_base_params(horizon=4)
    p["da_position_kw"] = [10.0] * 4
    p["bess"]["terminal_soc_min_kwh"] = 70.0
    p["da_bess_charge_kw"] = [0.0, 0.0, 0.0, 0.0]
    p["da_bess_discharge_kw"] = [0.0, 0.0, 0.0, 0.0]
    with pytest.raises(ValueError, match="terminal SoC"):
        calculate_intraday_redispatch(p)

    # Unreachable terminal SoC in 1 step
    p = _make_base_params(horizon=1)
    p["bess"]["soc_init_kwh"] = 10.0
    p["bess"]["terminal_soc_min_kwh"] = 85.0
    with pytest.raises(ValueError, match="Infeasible BESS trajectory"):
        calculate_intraday_redispatch(p)

    # Infeasible export cap when PV curtailment disabled
    p = _make_base_params(horizon=2, with_bess=False)
    p["allow_pv_curtailment"] = False
    p["da_demand_forecast_kw"] = [0.0, 0.0]
    p["da_pv_forecast_kw"] = [100.0, 100.0]
    p["grid_export_limit_kw"] = 10.0
    with pytest.raises(ValueError, match="Infeasible"):
        calculate_intraday_redispatch(p)


# ---------------------------------------------------------------------------
# 9. Non-Convex Negative-Price Concave Kink Regression & Runtime Tests
# ---------------------------------------------------------------------------


def test_negative_price_concave_kink_two_step_reproducer() -> None:
    """Negative prices create a concave kink at delta_e=0; DP must beat or match hold_da."""
    base: dict[str, Any] = {
        "da_demand_forecast_kw": [0.0, 0.0],
        "da_pv_forecast_kw": [0.0, 0.0],
        "id_demand_forecast_kw": [0.0, 0.0],
        "id_pv_forecast_kw": [0.0, 0.0],
        "actual_demand_kw": [0.0, 0.0],
        "actual_pv_kw": [0.0, 0.0],
        "da_import_price_eur_per_kwh": [-0.30, -0.30],
        "da_export_price_eur_per_kwh": [-0.30, -0.30],
        "id_ask_price_eur_per_kwh": [-0.30, -0.30],
        "id_bid_price_eur_per_kwh": [-0.30, -0.30],
        "imb_deficit_price_eur_per_kwh": [-0.30, -0.30],
        "imb_surplus_price_eur_per_kwh": [-0.30, -0.30],
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 10.0,
            "max_discharge_kw": 10.0,
            "charge_efficiency": 0.80,
            "discharge_efficiency": 0.825,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 90.0,
            "soc_init_kwh": 50.0,
            "enforce_cyclic_soc": True,
            "degradation_cost_eur_per_kwh": 0.0,
        },
    }

    # Case A: Provided feasible cyclic DA schedule achieving exactly -1.02 EUR
    # Charge 10 kW (+8 kWh) in step 0, discharge 6.6 kW (-8 kWh) in step 1 -> net 3.4 kWh * (-0.30) = -1.02
    provided = copy.deepcopy(base)
    provided["da_position_kw"] = [10.0, -6.6]
    provided["da_bess_charge_kw"] = [10.0, 0.0]
    provided["da_bess_discharge_kw"] = [0.0, 6.6]

    res_prov = calculate_intraday_redispatch(provided)
    _assert_additive_cost_reconciliation(res_prov, tol=1e-9)
    _assert_physical_conservation(provided, res_prov, tol=1e-9)

    bm_p = res_prov["benchmarks"]
    assert math.isclose(bm_p["hold_da_baseline"]["total_cost_eur"], -1.02, abs_tol=1e-9)
    assert bm_p["rt_bess_only"]["total_cost_eur"] <= -1.02 + 1e-9
    assert bm_p["perfect_foresight_oracle"]["total_cost_eur"] <= -1.02 + 1e-9
    assert res_prov["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-9
    assert res_prov["deltas"]["hold_da_information_regret_eur"] >= -1e-9
    assert res_prov["deltas"]["information_regret_eur"] >= -1e-9

    # Case B: Optimized DA (must also discover the exact -1.02 EUR single-mode cycle)
    res_opt = calculate_intraday_redispatch(base)
    _assert_additive_cost_reconciliation(res_opt, tol=1e-9)
    _assert_physical_conservation(base, res_opt, tol=1e-9)

    bm_o = res_opt["benchmarks"]
    assert math.isclose(bm_o["hold_da_baseline"]["total_cost_eur"], -1.02, abs_tol=1e-9)
    assert math.isclose(bm_o["rt_bess_only"]["total_cost_eur"], -1.02, abs_tol=1e-9)
    assert math.isclose(
        bm_o["perfect_foresight_oracle"]["total_cost_eur"], -1.02, abs_tol=1e-9
    )
    assert res_opt["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-9
    assert res_opt["deltas"]["hold_da_information_regret_eur"] >= -1e-9


def test_negative_price_randomized_multistep_dominance_and_conservation() -> None:
    """50 randomized multi-step negative-price trials maintain dominance and exact physics."""
    rng = random.Random(26414)

    for trial in range(50):
        horizon = rng.randint(2, 16)
        dt = rng.choice([0.25, 0.5, 1.0])
        act_d = [rng.uniform(0.0, 50.0) for _ in range(horizon)]
        act_pv = [rng.uniform(0.0, 40.0) for _ in range(horizon)]
        da_d = [max(0.0, d + rng.uniform(-8.0, 8.0)) for d in act_d]
        da_pv = [max(0.0, p + rng.uniform(-8.0, 8.0)) for p in act_pv]
        id_d = [max(0.0, 0.5 * (d + a)) for d, a in zip(da_d, act_d, strict=True)]
        id_pv = [max(0.0, 0.5 * (p + a)) for p, a in zip(da_pv, act_pv, strict=True)]

        # Predominantly negative prices to trigger non-convex kinks across steps
        da_imp = [rng.uniform(-0.55, 0.10) for _ in range(horizon)]
        da_exp = [p - rng.uniform(0.0, 0.05) for p in da_imp]
        id_fee = rng.uniform(0.0, 0.005)
        id_ask = [p + rng.uniform(0.005, 0.04) for p in da_imp]
        id_bid = [p - rng.uniform(0.005, 0.04) for p in da_exp]
        imb_def = [a + id_fee + rng.uniform(0.01, 0.12) for a in id_ask]
        imb_surp = [b - id_fee - rng.uniform(0.01, 0.12) for b in id_bid]

        cap = rng.uniform(10.0, 120.0)
        soc_min = cap * rng.uniform(0.0, 0.2)
        soc_max = cap * rng.uniform(0.8, 1.0)
        soc_init = rng.uniform(soc_min, soc_max)

        params: dict[str, Any] = {
            "da_demand_forecast_kw": da_d,
            "da_pv_forecast_kw": da_pv,
            "id_demand_forecast_kw": id_d,
            "id_pv_forecast_kw": id_pv,
            "actual_demand_kw": act_d,
            "actual_pv_kw": act_pv,
            "da_import_price_eur_per_kwh": da_imp,
            "da_export_price_eur_per_kwh": da_exp,
            "id_fee_eur_per_kwh": id_fee,
            "imb_deficit_price_eur_per_kwh": imb_def,
            "imb_surplus_price_eur_per_kwh": imb_surp,
            "id_gate_open": [rng.random() > 0.25 for _ in range(horizon)],
            "grid_import_limit_kw": 200.0,
            "grid_export_limit_kw": 200.0,
            "dt_hours": dt,
            "voll_eur_per_kwh": 3.0,
            "bess": {
                "capacity_kwh": cap,
                "max_charge_kw": rng.uniform(8.0, 50.0),
                "max_discharge_kw": rng.uniform(8.0, 50.0),
                "charge_efficiency": rng.uniform(0.75, 0.96),
                "discharge_efficiency": rng.uniform(0.75, 0.96),
                "soc_min_kwh": soc_min,
                "soc_max_kwh": soc_max,
                "soc_init_kwh": soc_init,
                "enforce_cyclic_soc": (trial % 2 == 0),
                "degradation_cost_eur_per_kwh": rng.choice([0.0, 0.002, 0.01]),
            },
        }
        if trial % 2 == 0:
            params["id_ask_tiers"] = [
                [(id_ask[t], 15.0), (id_ask[t] + 0.02, 45.0)] for t in range(horizon)
            ]
            params["id_bid_tiers"] = [
                [(id_bid[t], 15.0), (id_bid[t] - 0.02, 45.0)] for t in range(horizon)
            ]
        else:
            params["id_ask_price_eur_per_kwh"] = id_ask
            params["id_bid_price_eur_per_kwh"] = id_bid
            params["id_liquidity_limit_kw"] = 80.0

        res = calculate_intraday_redispatch(params)
        _assert_additive_cost_reconciliation(res, tol=1e-7)
        _assert_physical_conservation(params, res, tol=1e-7)
        assert res["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-6
        assert res["deltas"]["hold_da_information_regret_eur"] >= -1e-6
        assert res["deltas"]["information_regret_eur"] >= -1e-6


@pytest.mark.parametrize(
    ("usable_cap", "soc_min"),
    [
        (0.0, 0.0),
        (1e-12, 0.0),
        (1e-9, 0.0),
        (1e-6, 0.0),
        (1e-9, 1000.0),
    ],
)
def test_negative_price_tiny_and_zero_usable_cap_no_crash(
    usable_cap: float,
    soc_min: float,
) -> None:
    """Scale-proportional x_tol and zero-cap guard prevent crashes on tiny usable capacity."""
    params: dict[str, Any] = {
        "da_demand_forecast_kw": [0.0, 0.0, 0.0, 0.0],
        "da_pv_forecast_kw": [0.0, 0.0, 0.0, 0.0],
        "id_demand_forecast_kw": [0.0, 0.0, 0.0, 0.0],
        "id_pv_forecast_kw": [0.0, 0.0, 0.0, 0.0],
        "actual_demand_kw": [0.0, 0.0, 0.0, 0.0],
        "actual_pv_kw": [0.0, 0.0, 0.0, 0.0],
        "da_import_price_eur_per_kwh": [-0.40, -0.35, -0.45, -0.30],
        "da_export_price_eur_per_kwh": [-0.40, -0.35, -0.45, -0.30],
        "id_ask_price_eur_per_kwh": [-0.38, -0.33, -0.43, -0.28],
        "id_bid_price_eur_per_kwh": [-0.42, -0.37, -0.47, -0.32],
        "imb_deficit_price_eur_per_kwh": [-0.35, -0.30, -0.40, -0.25],
        "imb_surplus_price_eur_per_kwh": [-0.45, -0.40, -0.50, -0.35],
        "bess": {
            "capacity_kwh": soc_min + usable_cap + 1.0,
            "max_charge_kw": 10.0,
            "max_discharge_kw": 10.0,
            "charge_efficiency": 0.90,
            "discharge_efficiency": 0.90,
            "soc_min_kwh": soc_min,
            "soc_max_kwh": soc_min + usable_cap,
            "soc_init_kwh": soc_min + 0.5 * usable_cap,
            "enforce_cyclic_soc": True,
            "degradation_cost_eur_per_kwh": 0.0,
        },
    }
    res = calculate_intraday_redispatch(params)
    _assert_additive_cost_reconciliation(res, tol=1e-8)
    _assert_physical_conservation(params, res, tol=1e-8)
    assert res["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-9
    assert res["deltas"]["hold_da_information_regret_eur"] >= -1e-9


def test_negative_price_infeasible_trajectory_raises() -> None:
    """Infeasible terminal SoC under negative prices raises ValueError cleanly."""
    params = _make_base_params(horizon=1)
    params["da_import_price_eur_per_kwh"] = [-0.30]
    params["da_export_price_eur_per_kwh"] = [-0.30]
    params["id_ask_price_eur_per_kwh"] = [-0.28]
    params["id_bid_price_eur_per_kwh"] = [-0.32]
    params["imb_deficit_price_eur_per_kwh"] = [-0.25]
    params["imb_surplus_price_eur_per_kwh"] = [-0.35]
    params["bess"]["soc_init_kwh"] = 10.0
    params["bess"]["terminal_soc_min_kwh"] = 85.0
    with pytest.raises(ValueError, match="Infeasible BESS trajectory"):
        calculate_intraday_redispatch(params)


def test_negative_price_168h_15min_runtime_and_feasibility() -> None:
    """Sustained 168h 15-min (672-step) negative-price horizon stays fast and exact."""
    steps = 672
    rng = random.Random(16815)
    da_imp = [
        -0.15 - 0.15 * math.sin(2.0 * math.pi * i / 96) + rng.uniform(-0.04, 0.04)
        for i in range(steps)
    ]
    da_exp = [p - 0.02 for p in da_imp]
    id_ask = [p + 0.02 for p in da_imp]
    id_bid = [p - 0.02 for p in da_exp]
    imb_def = [a + 0.05 for a in id_ask]
    imb_surp = [b - 0.05 for b in id_bid]

    da_d = [40.0 + 15.0 * math.sin(2.0 * math.pi * i / 96) for i in range(steps)]
    da_pv = [
        max(0.0, 30.0 * math.sin(2.0 * math.pi * ((i % 96) - 24) / 48))
        for i in range(steps)
    ]
    params: dict[str, Any] = {
        "da_demand_forecast_kw": da_d,
        "da_pv_forecast_kw": da_pv,
        "id_demand_forecast_kw": [d * 1.02 for d in da_d],
        "id_pv_forecast_kw": [p * 0.97 for p in da_pv],
        "actual_demand_kw": [d * 1.03 for d in da_d],
        "actual_pv_kw": [p * 0.95 for p in da_pv],
        "da_import_price_eur_per_kwh": da_imp,
        "da_export_price_eur_per_kwh": da_exp,
        "id_ask_price_eur_per_kwh": id_ask,
        "id_bid_price_eur_per_kwh": id_bid,
        "imb_deficit_price_eur_per_kwh": imb_def,
        "imb_surplus_price_eur_per_kwh": imb_surp,
        "grid_import_limit_kw": 200.0,
        "grid_export_limit_kw": 200.0,
        "dt_hours": 0.25,
        "bess": {
            "capacity_kwh": 100.0,
            "max_charge_kw": 40.0,
            "max_discharge_kw": 40.0,
            "charge_efficiency": 0.90,
            "discharge_efficiency": 0.90,
            "soc_min_kwh": 10.0,
            "soc_max_kwh": 90.0,
            "soc_init_kwh": 50.0,
            "enforce_cyclic_soc": True,
            "degradation_cost_eur_per_kwh": 0.002,
        },
    }

    t0 = time.perf_counter()
    res = calculate_intraday_redispatch(params)
    elapsed = time.perf_counter() - t0

    assert elapsed < 5.0, f"168h 15-min negative-price run too slow: {elapsed:.3f}s"
    _assert_additive_cost_reconciliation(res, tol=1e-7)
    _assert_physical_conservation(params, res, tol=1e-7)
    assert res["deltas"]["rt_bess_vs_hold_da_savings_eur"] >= -1e-6
    assert res["deltas"]["hold_da_information_regret_eur"] >= -1e-6
    assert res["deltas"]["information_regret_eur"] >= -1e-6
