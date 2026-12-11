"""Unit and analytical tests for EU EMD 2024/1711 & EFET PPA/CfD hedging engine."""

from __future__ import annotations

import math
from typing import Any

import pytest

from app.services.calculations.ppa_hedging_settlement import (
    compute_renewable_capture_metrics,
    evaluate_ppa_hedging_portfolio,
    settle_ppa_contract,
    settle_two_way_cfd,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _synthetic_year_series(
    n_steps: int,
    dt_hours: float,
) -> tuple[list[float], list[float]]:
    """Deterministic renewable generation (MW) and volatile spot price (EUR/MWh)."""
    gen_mw: list[float] = []
    spot: list[float] = []
    steps_per_day = int(round(24.0 / dt_hours))
    for idx in range(n_steps):
        hour_of_day = (idx % steps_per_day) * dt_hours
        day_of_year = idx // steps_per_day
        # Solar + wind blend (strictly non-negative, 0..25 MW)
        solar = max(0.0, math.sin((hour_of_day - 6.0) * math.pi / 12.0)) * 18.0
        wind = 4.0 + 3.0 * math.sin(2.0 * math.pi * day_of_year / 14.0 + idx * 0.03)
        gen = max(0.0, solar + wind)
        # Spot price depressed during high solar hours and periodic negative weekends
        base_price = (
            75.0
            - 35.0 * (solar / 18.0)
            + 25.0 * math.cos(2.0 * math.pi * day_of_year / 7.0)
        )
        if day_of_year % 21 == 0 and 10.0 <= hour_of_day < 17.0:
            base_price = -18.5  # 7h consecutive negative streak
        elif day_of_year % 21 == 10 and 11.0 <= hour_of_day < 16.0:
            base_price = -8.0  # 5h consecutive negative streak (below 6h threshold)
        gen_mw.append(gen)
        spot.append(base_price)
    return gen_mw, spot


# ---------------------------------------------------------------------------
# 1. Capture Price & Profile Risk Metrics
# ---------------------------------------------------------------------------
class TestComputeRenewableCaptureMetrics:
    def test_analytical_solar_cannibalization_and_capture_rate(self) -> None:
        # 4 hours: night (0 MW @ 100), morning (2 MW @ 80), noon (6 MW @ 20), evening (2 MW @ 80)
        result = compute_renewable_capture_metrics(
            {
                "generation_mw": [0.0, 2.0, 6.0, 2.0],
                "spot_price_eur_per_mwh": [100.0, 80.0, 20.0, 80.0],
                "dt_hours": 1.0,
            }
        )
        # Total gen = 10 MWh; merchant rev = 0 + 160 + 120 + 160 = 440 EUR
        # Baseload = (100 + 80 + 20 + 80)/4 = 70 EUR/MWh
        # Capture price = 440 / 10 = 44 EUR/MWh; capture rate = 44 / 70
        # Cannibalization = 70 - 44 = 26 EUR/MWh; profile risk = 26 * 10 = 260 EUR
        assert result["total_generation_mwh"] == pytest.approx(10.0)
        assert result["merchant_revenue_eur"] == pytest.approx(440.0)
        assert result["baseload_price_eur_per_mwh"] == pytest.approx(70.0)
        assert result["capture_price_eur_per_mwh"] == pytest.approx(44.0)
        assert result["capture_rate"] == pytest.approx(44.0 / 70.0)
        assert result["cannibalization_discount_eur_per_mwh"] == pytest.approx(26.0)
        assert result["profile_risk_cost_eur"] == pytest.approx(260.0)
        assert result["negative_price_steps"] == 0
        assert result["max_negative_streak_hours"] == 0.0
        assert result["suspended_steps"] == [False, False, False, False]

    def test_capture_rate_scale_invariance_and_kw_equivalence(self) -> None:
        base_gen = [1.5, 4.0, 9.5, 6.0, 2.0, 0.5]
        spot = [60.0, 40.0, -10.0, 15.0, 70.0, 90.0]
        base = compute_renewable_capture_metrics(
            {"generation_mw": base_gen, "spot_price_eur_per_mwh": spot}
        )
        scaled = compute_renewable_capture_metrics(
            {
                "generation_mw": [g * 7.5 for g in base_gen],
                "spot_price_eur_per_mwh": spot,
            }
        )
        kw_res = compute_renewable_capture_metrics(
            {
                "generation_kw": [g * 1000.0 for g in base_gen],
                "spot_price_eur_per_mwh": spot,
            }
        )
        assert scaled["capture_price_eur_per_mwh"] == pytest.approx(
            base["capture_price_eur_per_mwh"]
        )
        assert scaled["capture_rate"] == pytest.approx(base["capture_rate"])
        assert scaled["cannibalization_discount_eur_per_mwh"] == pytest.approx(
            base["cannibalization_discount_eur_per_mwh"]
        )
        assert scaled["negative_price_generation_share"] == pytest.approx(
            base["negative_price_generation_share"]
        )
        assert scaled["profile_risk_cost_eur"] == pytest.approx(
            base["profile_risk_cost_eur"] * 7.5
        )
        assert kw_res["total_generation_mwh"] == pytest.approx(
            base["total_generation_mwh"]
        )
        assert kw_res["capture_price_eur_per_mwh"] == pytest.approx(
            base["capture_price_eur_per_mwh"]
        )

    def test_flat_generation_has_unity_capture_rate(self) -> None:
        result = compute_renewable_capture_metrics(
            {
                "generation_mw": [5.0, 5.0, 5.0, 5.0],
                "spot_price_eur_per_mwh": [20.0, 60.0, 100.0, 60.0],
            }
        )
        assert result["capture_rate"] == pytest.approx(1.0)
        assert result["cannibalization_discount_eur_per_mwh"] == pytest.approx(0.0)
        assert result["profile_risk_cost_eur"] == pytest.approx(0.0)

    def test_exact_5h_vs_6h_negative_streak_boundary_and_zero_price_strictness(
        self,
    ) -> None:
        # 5 negative hours (indices 1..5), separated by exact 0.0 (index 6 — NOT negative!),
        # followed by 6 negative hours (indices 7..12), then positive (index 13).
        spot = [
            10.0,
            -5.0,
            -5.0,
            -5.0,
            -5.0,
            -5.0,
            0.0,
            -1.0,
            -2.0,
            -3.0,
            -4.0,
            -5.0,
            -6.0,
            20.0,
        ]
        gen = [10.0] * len(spot)
        res = compute_renewable_capture_metrics(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 1.0,
                "suspension_streak_hours": 6.0,
            }
        )
        expected_mask = [False] * 7 + [True] * 6 + [False]
        assert res["negative_price_steps"] == 11
        assert res["negative_price_generation_mwh"] == pytest.approx(110.0)
        assert res["negative_price_generation_share"] == pytest.approx(11.0 / 14.0)
        assert res["max_negative_streak_hours"] == pytest.approx(6.0)
        assert res["negative_streak_count"] == 1
        assert res["suspended_steps"] == expected_mask
        assert res["suspended_step_count"] == 6
        assert res["suspended_generation_mwh"] == pytest.approx(60.0)

    def test_15min_mtu_23_vs_24_step_suspension_boundary(self) -> None:
        # dt = 0.25h -> 6h = 24 consecutive steps.
        # 23 negative steps (5.75h) must NOT suspend; 24 negative steps (6.0h) MUST suspend.
        spot = [50.0] + [-10.0] * 23 + [10.0] + [-10.0] * 24 + [50.0]
        gen = [4.0] * len(spot)  # 1 MWh per 15-min step
        res = compute_renewable_capture_metrics(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 0.25,
                "suspension_streak_hours": 6.0,
            }
        )
        assert res["suspension_streak_steps"] == 24
        assert res["max_negative_streak_hours"] == pytest.approx(6.0)
        assert res["suspended_step_count"] == 24
        assert res["suspended_generation_mwh"] == pytest.approx(24.0)
        assert not any(res["suspended_steps"][1:24])
        assert all(res["suspended_steps"][25:49])

    def test_zero_generation_zero_baseload_and_disabled_suspension(self) -> None:
        zero_gen = compute_renewable_capture_metrics(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [-10.0, -20.0],
                "suspension_streak_hours": None,
            }
        )
        assert zero_gen["capture_price_eur_per_mwh"] is None
        assert zero_gen["capture_rate"] is None
        assert zero_gen["cannibalization_discount_eur_per_mwh"] is None
        assert zero_gen["profile_risk_cost_eur"] == 0.0
        assert zero_gen["negative_price_generation_share"] == 0.0
        assert zero_gen["suspension_streak_steps"] is None
        assert zero_gen["suspended_steps"] == [False, False]

        zero_base = compute_renewable_capture_metrics(
            {
                "generation_mw": [2.0, 4.0],
                "spot_price_eur_per_mwh": [-50.0, 50.0],
            }
        )
        assert zero_base["baseload_price_eur_per_mwh"] == pytest.approx(0.0)
        assert zero_base["capture_price_eur_per_mwh"] == pytest.approx(100.0 / 6.0)
        assert zero_base["capture_rate"] is None


# ---------------------------------------------------------------------------
# 2. PPA Settlement (PaP, Baseload, Shaped, PaN + Negative Price Clauses)
# ---------------------------------------------------------------------------
class TestSettlePpaContract:
    def test_pay_as_produced_full_and_partial_hedge(self) -> None:
        gen = [10.0, 20.0, 0.0, 10.0]
        spot = [40.0, 80.0, 100.0, 60.0]
        # Full 100% PaP at 70 EUR/MWh -> realized price == 70 exactly, volume_risk == 0
        full = settle_ppa_contract(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 70.0,
                "contract_type": "pay_as_produced",
                "hedge_ratio": 1.0,
            }
        )
        # Merchant: 400 + 1600 + 0 + 600 = 2600 EUR; Total gen = 40 MWh
        # Realized = 70 * 40 = 2800 EUR; PPA settlement = +200 EUR
        assert full["merchant_revenue_eur"] == pytest.approx(2600.0)
        assert full["ppa_settlement_eur"] == pytest.approx(200.0)
        assert full["imbalance_cost_eur"] == pytest.approx(0.0)
        assert full["total_realized_revenue_eur"] == pytest.approx(2800.0)
        assert full["realized_price_eur_per_mwh"] == pytest.approx(70.0)
        assert full["buyer_net_payment_eur"] == pytest.approx(2800.0)
        assert full["volume_risk_eur"] == pytest.approx(0.0)
        assert full["cashflow_reconciled"] is True

        # 50% PaP: half hedged at 70, half merchant at 65 capture -> 67.5 EUR/MWh
        partial = settle_ppa_contract(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 70.0,
                "contract_type": "pay_as_produced",
                "hedge_ratio": 0.5,
            }
        )
        assert partial["ppa_settlement_eur"] == pytest.approx(100.0)
        assert partial["total_realized_revenue_eur"] == pytest.approx(2700.0)
        assert partial["realized_price_eur_per_mwh"] == pytest.approx(67.5)
        assert partial["volume_risk_eur"] == pytest.approx(0.0)
        assert partial["cashflow_reconciled"] is True

    def test_baseload_ppa_profile_equals_volume_risk_when_fully_hedged(self) -> None:
        # 4 hours, mean gen = 5 MW, baseload = 5 MW (Q == G == 20 MWh)
        gen = [0.0, 10.0, 10.0, 0.0]
        spot = [100.0, 40.0, 40.0, 100.0]
        res = settle_ppa_contract(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 70.0,
                "contract_type": "baseload",
                "baseload_mw": 5.0,
            }
        )
        # Baseload price = 70; Capture price = 40; Profile risk = (70-40)*20 = 600 EUR
        # Merchant = 800 EUR; PPA diff = (70-100)*5 + (70-40)*5 + (70-40)*5 + (70-100)*5 = 0 EUR
        # Seller must buy deficit at 100 (10 MWh = -1000) and sell surplus at 40 (10 MWh = +400)
        # Net = 70*20 - 600 = 800 EUR -> volume_risk == profile_risk == 600 EUR!
        assert res["merchant_revenue_eur"] == pytest.approx(800.0)
        assert res["ppa_settlement_eur"] == pytest.approx(0.0)
        assert res["total_realized_revenue_eur"] == pytest.approx(800.0)
        assert res["total_deficit_mwh"] == pytest.approx(10.0)
        assert res["total_surplus_mwh"] == pytest.approx(10.0)
        assert res["profile_risk_eur"] == pytest.approx(600.0)
        assert res["volume_risk_eur"] == pytest.approx(600.0)
        assert res["buyer_net_payment_eur"] == pytest.approx(1400.0)
        assert res["cashflow_reconciled"] is True

    def test_shaped_ppa_analytical_settlement(self) -> None:
        res = settle_ppa_contract(
            {
                "generation_mw": [2.0, 8.0, 6.0],
                "contracted_mw": [2.0, 6.0, 8.0],
                "spot_price_eur_per_mwh": [50.0, 60.0, 90.0],
                "strike_eur_per_mwh": 70.0,
                "contract_type": "shaped",
                "dt_hours": 0.5,
            }
        )
        # MWh: gen=[1, 4, 3], q=[1, 3, 4]
        # Merchant: 50 + 240 + 270 = 560
        # PPA diff: (70-50)*1 + (70-60)*3 + (70-90)*4 = 20 + 30 - 80 = -30
        # Total realized = 530; Buyer net = 70 * 8 = 560
        assert res["merchant_revenue_eur"] == pytest.approx(560.0)
        assert res["ppa_settlement_eur"] == pytest.approx(-30.0)
        assert res["total_realized_revenue_eur"] == pytest.approx(530.0)
        assert res["buyer_net_payment_eur"] == pytest.approx(560.0)
        assert res["total_surplus_mwh"] == pytest.approx(1.0)
        assert res["total_deficit_mwh"] == pytest.approx(1.0)
        assert res["cashflow_reconciled"] is True

    def test_pay_as_nominated_imbalance_short_and_long_spreads(self) -> None:
        # Step 0: exact nomination (gen=10, nom=10)
        # Step 1: short 3 MWh (gen=7, nom=10), spot=60, imb_short=85 -> extra cost = 3*(85-60)=75
        # Step 2: long 4 MWh (gen=14, nom=10), spot=60, imb_long=45 -> extra cost = 4*(60-45)=60
        res = settle_ppa_contract(
            {
                "generation_mw": [10.0, 7.0, 14.0],
                "nominated_mw": [10.0, 10.0, 10.0],
                "spot_price_eur_per_mwh": [60.0, 60.0, 60.0],
                "imbalance_short_eur_per_mwh": [85.0, 85.0, 85.0],
                "imbalance_long_eur_per_mwh": 45.0,  # scalar form
                "strike_eur_per_mwh": 75.0,
                "contract_type": "pay_as_nominated",
            }
        )
        # Direct verification:
        # Step 0: 75*10 = 750
        # Step 1: 75*10 - 3*85 = 750 - 255 = 495
        # Step 2: 75*10 + 4*45 = 750 + 180 = 930
        # Total = 2175 EUR!
        assert res["imbalance_cost_eur"] == pytest.approx(135.0)
        assert res["merchant_revenue_eur"] == pytest.approx(31.0 * 60.0)
        assert res["ppa_settlement_eur"] == pytest.approx(30.0 * 15.0)
        assert res["total_realized_revenue_eur"] == pytest.approx(2175.0)
        assert res["volume_risk_eur"] == pytest.approx(135.0)
        assert res["cashflow_reconciled"] is True

    def test_negative_price_rules_zero_floor_suspend_and_curtail(self) -> None:
        # 5 negative hours (paid under suspend_on_streak), 1 positive hour, 6 negative hours (suspended!)
        spot = [-20.0] * 5 + [50.0] + [-20.0] * 6
        gen = [10.0] * 12

        common: dict[str, Any] = {
            "generation_mw": gen,
            "spot_price_eur_per_mwh": spot,
            "strike_eur_per_mwh": 60.0,
            "contract_type": "pay_as_produced",
            "suspension_streak_hours": 6.0,
        }
        r_none = settle_ppa_contract({**common, "negative_price_rule": "none"})
        r_floor = settle_ppa_contract({**common, "negative_price_rule": "zero_floor"})
        r_susp = settle_ppa_contract(
            {**common, "negative_price_rule": "suspend_on_streak"}
        )
        r_curt = settle_ppa_contract(
            {**common, "negative_price_rule": "curtail_on_negative"}
        )

        # "none": all 120 MWh at 60 EUR/MWh = 7200 EUR
        assert r_none["total_realized_revenue_eur"] == pytest.approx(7200.0)
        assert r_none["buyer_net_payment_eur"] == pytest.approx(7200.0)

        # "zero_floor": 11 negative steps yield 0 EUR, 1 positive step yields 600 EUR
        assert r_floor["total_realized_revenue_eur"] == pytest.approx(600.0)
        assert r_floor["buyer_net_payment_eur"] == pytest.approx(600.0)

        # "suspend_on_streak": 5h streak STILL paid (5*600=3000), 1 pos (600),
        # 6h streak suspended -> merchant loss 6 * 10 * (-20) = -1200 -> net = 2400 EUR
        assert r_susp["suspended_steps_count"] == 6
        assert r_susp["total_realized_revenue_eur"] == pytest.approx(2400.0)
        assert r_susp["buyer_net_payment_eur"] == pytest.approx(3600.0 - 1200.0)

        # "curtail_on_negative": all 11 negative steps curtailed (0 MWh, 0 EUR),
        # only positive hour delivered (10 MWh @ 60 = 600 EUR)
        assert r_curt["curtailed_generation_mwh"] == pytest.approx(110.0)
        assert r_curt["total_generation_mwh"] == pytest.approx(10.0)
        assert r_curt["total_realized_revenue_eur"] == pytest.approx(600.0)
        assert r_curt["realized_price_eur_per_mwh"] == pytest.approx(60.0)

        for r in (r_none, r_floor, r_susp, r_curt):
            assert r["cashflow_reconciled"] is True

    def test_zero_generation_ppa_edge_cases(self) -> None:
        pap_zero = settle_ppa_contract(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [50.0, 60.0],
                "strike_eur_per_mwh": 70.0,
                "contract_type": "pay_as_produced",
            }
        )
        assert pap_zero["realized_price_eur_per_mwh"] is None
        assert pap_zero["volume_risk_eur"] == 0.0
        assert pap_zero["cashflow_reconciled"] is True

        base_zero = settle_ppa_contract(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [50.0, 60.0],
                "strike_eur_per_mwh": 70.0,
                "contract_type": "baseload",
                "baseload_mw": 2.0,
            }
        )
        assert base_zero["realized_price_eur_per_mwh"] is None
        assert base_zero["volume_risk_eur"] == pytest.approx(220.0)
        assert base_zero["total_realized_revenue_eur"] == pytest.approx(
            (70.0 - 50.0) * 2.0 + (70.0 - 60.0) * 2.0
        )
        assert base_zero["cashflow_reconciled"] is True


# ---------------------------------------------------------------------------
# 3. EU EMD 2024/1711 Two-Way CfD Settlement
# ---------------------------------------------------------------------------
class TestSettleTwoWayCfd:
    def test_symmetric_two_way_cfd_support_and_clawback_symmetry(self) -> None:
        # Strike = 70; spot symmetric around strike: [40, 70, 100] with equal gen 10 MW
        res = settle_two_way_cfd(
            {
                "generation_mw": [10.0, 10.0, 10.0],
                "spot_price_eur_per_mwh": [40.0, 70.0, 100.0],
                "strike_eur_per_mwh": 70.0,
            }
        )
        assert res["cfd_support_eur"] == pytest.approx(300.0)
        assert res["cfd_clawback_eur"] == pytest.approx(300.0)
        assert res["net_cfd_settlement_eur"] == pytest.approx(0.0)
        assert res["counterparty_net_cashflow_eur"] == pytest.approx(0.0)
        assert res["total_generator_revenue_eur"] == pytest.approx(2100.0)
        assert res["realized_price_eur_per_mwh"] == pytest.approx(70.0)
        assert res["cashflow_reconciled"] is True

    def test_collar_deadband_support_and_clawback(self) -> None:
        # Deadband [60, 80] around strike 70; spot = [40, 60, 70, 80, 110]
        res = settle_two_way_cfd(
            {
                "generation_mw": [5.0, 5.0, 5.0, 5.0, 5.0],
                "spot_price_eur_per_mwh": [40.0, 60.0, 70.0, 80.0, 110.0],
                "strike_eur_per_mwh": 70.0,
                "collar_low_eur_per_mwh": 60.0,
                "collar_high_eur_per_mwh": 80.0,
            }
        )
        # Step 0 (40 < 60): support = (60-40)*5 = 100
        # Steps 1,2,3 (60, 70, 80 in [60, 80]): deadband -> 0
        # Step 4 (110 > 80): clawback = (110-80)*5 = 150
        assert res["step_cfd_support_eur"] == pytest.approx([100.0, 0.0, 0.0, 0.0, 0.0])
        assert res["step_cfd_clawback_eur"] == pytest.approx(
            [0.0, 0.0, 0.0, 0.0, 150.0]
        )
        assert res["cfd_support_eur"] == pytest.approx(100.0)
        assert res["cfd_clawback_eur"] == pytest.approx(150.0)
        assert res["net_cfd_settlement_eur"] == pytest.approx(-50.0)
        assert res["counterparty_net_cashflow_eur"] == pytest.approx(50.0)
        assert res["merchant_revenue_eur"] == pytest.approx(
            5.0 * (40 + 60 + 70 + 80 + 110)
        )
        assert res["total_generator_revenue_eur"] == pytest.approx(1800.0 - 50.0)
        assert res["cashflow_reconciled"] is True

    def test_cfd_6h_negative_price_suspension_boundary(self) -> None:
        # 5 negative hours (paid!), 1 positive hour, 6 negative hours (suspended!)
        spot = [-10.0] * 5 + [50.0] + [-10.0] * 6
        gen = [2.0] * 12
        res = settle_two_way_cfd(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 70.0,
                "negative_price_suspension_hours": 6.0,
            }
        )
        # 5h negative streak: support = 5 * (70 - (-10)) * 2 = 800
        # 1h positive at 50: support = 1 * (70 - 50) * 2 = 40
        # 6h negative streak: suspended -> support = 0, suspended_mwh = 12 MWh
        assert res["suspended_steps_count"] == 6
        assert res["suspended_mwh"] == pytest.approx(12.0)
        assert res["cfd_support_eur"] == pytest.approx(840.0)
        assert res["cfd_clawback_eur"] == pytest.approx(0.0)
        assert res["cashflow_reconciled"] is True

        # Disabling suspension (None) restores support on all 6 hours
        no_susp = settle_two_way_cfd(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 70.0,
                "negative_price_suspension_hours": None,
            }
        )
        assert no_susp["suspended_mwh"] == 0.0
        assert no_susp["cfd_support_eur"] == pytest.approx(840.0 + 6.0 * 80.0 * 2.0)
        assert no_susp["cashflow_reconciled"] is True

    def test_capability_deemed_generation_and_reference_cf_cfd(self) -> None:
        # Step 0: generator curtails during brief negative dip (gen=0, deemed=10 MWh, spot=-15)
        # Step 1: generator offline during high spike (gen=0, deemed=10 MWh, spot=120)
        deemed_res = settle_two_way_cfd(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [-15.0, 120.0],
                "strike_eur_per_mwh": 70.0,
                "deemed_generation_mwh": [10.0, 10.0],
            }
        )
        assert deemed_res["settlement_basis"] == "deemed_generation"
        assert deemed_res["merchant_revenue_eur"] == pytest.approx(0.0)
        assert deemed_res["cfd_support_eur"] == pytest.approx(850.0)
        assert deemed_res["cfd_clawback_eur"] == pytest.approx(500.0)
        assert deemed_res["net_cfd_settlement_eur"] == pytest.approx(350.0)
        assert deemed_res["total_generator_revenue_eur"] == pytest.approx(350.0)
        assert deemed_res["realized_price_eur_per_mwh"] is None
        assert deemed_res["cashflow_reconciled"] is True

        # Equivalent via reference_capacity_factor + installed_capacity_mw (20 MW * 0.5 * 1h = 10 MWh)
        cf_res = settle_two_way_cfd(
            {
                "generation_mw": [0.0, 0.0],
                "spot_price_eur_per_mwh": [-15.0, 120.0],
                "strike_eur_per_mwh": 70.0,
                "installed_capacity_mw": 20.0,
                "reference_capacity_factor": [0.5, 0.5],
            }
        )
        assert cf_res["total_cfd_volume_mwh"] == pytest.approx(20.0)
        assert cf_res["net_cfd_settlement_eur"] == pytest.approx(350.0)
        assert cf_res["cashflow_reconciled"] is True


# ---------------------------------------------------------------------------
# 4. Portfolio Hedge Effectiveness, VaR95 & CVaR95, Full-Year Conservation
# ---------------------------------------------------------------------------
class TestEvaluatePpaHedgingPortfolio:
    def test_exact_weighted_tail_var95_and_cvar95_analytical(self) -> None:
        # Case A: m = 20 buckets -> 5% tail = exact 1 bucket (index 0)
        merchant_20 = [float(i * 10) for i in range(1, 21)]  # 10, 20, ..., 200
        hedged_20 = [105.0] * 20
        r20 = evaluate_ppa_hedging_portfolio(
            {
                "merchant_cashflows_eur": merchant_20,
                "hedged_cashflows_eur": hedged_20,
                "bucket_steps": 1,
            }
        )
        assert r20["merchant_var95_eur"] == pytest.approx(10.0)
        assert r20["merchant_cvar95_eur"] == pytest.approx(10.0)
        assert r20["hedged_var95_eur"] == pytest.approx(105.0)
        assert r20["hedged_cvar95_eur"] == pytest.approx(105.0)
        assert r20["cvar95_uplift_eur"] == pytest.approx(95.0)
        assert r20["variance_reduction_pct"] == pytest.approx(100.0)
        assert r20["cashflow_reconciled"] is True

        # Case B: m = 365 buckets -> 5% tail = 18.25 buckets -> exact weighted average of 0..17 + 0.25*18
        merchant_365 = [float(i) for i in range(365)]
        hedged_365 = [182.0] * 365
        r365 = evaluate_ppa_hedging_portfolio(
            {
                "merchant_cashflows_eur": merchant_365,
                "hedged_cashflows_eur": hedged_365,
                "bucket_steps": 1,
            }
        )
        # sum(0..17) = 153; 153 + 0.25 * 18 = 157.5; 157.5 / 18.25 = 630 / 73
        expected_cvar = (153.0 + 0.25 * 18.0) / 18.25
        assert r365["merchant_var95_eur"] == pytest.approx(18.0)
        assert r365["merchant_cvar95_eur"] == pytest.approx(expected_cvar)
        assert r365["hedged_cvar95_eur"] == pytest.approx(182.0)
        assert r365["cvar95_uplift_eur"] == pytest.approx(182.0 - expected_cvar)
        assert r365["cashflow_reconciled"] is True

        # Case C: m = 10 buckets -> 5% tail = 0.5 bucket -> index 0
        r10 = evaluate_ppa_hedging_portfolio(
            {
                "merchant_cashflows_eur": [float(i) for i in range(10)],
                "hedged_cashflows_eur": [5.0] * 10,
                "bucket_steps": 1,
            }
        )
        assert r10["merchant_var95_eur"] == pytest.approx(0.0)
        assert r10["merchant_cvar95_eur"] == pytest.approx(0.0)

        # Case D: zero variance merchant vs zero variance hedged -> 0.0%
        r_const = evaluate_ppa_hedging_portfolio(
            {
                "merchant_cashflows_eur": [50.0, 50.0, 50.0],
                "hedged_cashflows_eur": [50.0, 50.0, 50.0],
                "bucket_steps": 1,
            }
        )
        assert r_const["variance_reduction_pct"] == pytest.approx(0.0)

        # Case E: zero variance merchant vs non-zero hedged -> None
        r_inc = evaluate_ppa_hedging_portfolio(
            {
                "merchant_cashflows_eur": [50.0, 50.0, 50.0],
                "hedged_cashflows_eur": [40.0, 50.0, 60.0],
                "bucket_steps": 1,
            }
        )
        assert r_inc["variance_reduction_pct"] is None

    def test_24h_default_bucketing_and_variance_reduction_proof(self) -> None:
        # 24h volatile spot prices with constant 10 MW generation -> 100% PaP eliminates all variance
        spot = [(-10.0 + 10.0 * i) for i in range(24)]
        gen = [10.0] * 24
        res = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "strike_eur_per_mwh": 105.0,
                "contract_type": "pay_as_produced",
            }
        )
        assert res["bucket_steps"] == 1
        assert res["n_buckets"] == 24
        assert res["variance_reduction_pct"] == pytest.approx(100.0)
        assert res["cvar95_uplift_eur"] > 0.0
        assert res["hedged_cvar95_eur"] <= res["hedged_var95_eur"] + 1e-12
        assert res["merchant_cvar95_eur"] <= res["merchant_var95_eur"] + 1e-12
        assert res["cashflow_reconciled"] is True

    def test_multi_contract_overlay_and_single_contract_list(self) -> None:
        gen = [10.0] * 48
        spot = [20.0 if i % 2 == 0 else 120.0 for i in range(48)]

        # 50% PaP at 70 + 50% Two-Way CfD via deemed_generation at 70 -> 100% hedged at 70!
        multi = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "bucket_steps": 1,
                "contracts": [
                    {
                        "hedge_type": "ppa",
                        "contract_type": "pay_as_produced",
                        "hedge_ratio": 0.5,
                        "strike_eur_per_mwh": 70.0,
                    },
                    {
                        "hedge_type": "two_way_cfd",
                        "strike_eur_per_mwh": 70.0,
                        "deemed_generation_mwh": [5.0] * 48,
                    },
                ],
            }
        )
        assert multi["variance_reduction_pct"] == pytest.approx(100.0)
        assert multi["total_hedged_revenue_eur"] == pytest.approx(48.0 * 10.0 * 70.0)
        assert multi["cashflow_reconciled"] is True
        assert isinstance(multi["settlement_summary"], list)
        assert len(multi["settlement_summary"]) == 2

        # Single-item contracts list with PPA and with CfD
        single_ppa = evaluate_ppa_hedging_portfolio(
            {
                "generation_kw": [g * 1000.0 for g in gen],
                "spot_price_eur_per_mwh": spot,
                "contracts": [
                    {
                        "hedge_type": "ppa",
                        "contract_type": "pay_as_produced",
                        "strike_eur_per_mwh": 70.0,
                    }
                ],
            }
        )
        assert single_ppa["cashflow_reconciled"] is True
        assert single_ppa["bucket_steps"] == 24
        assert single_ppa["n_buckets"] == 2

        single_cfd = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen,
                "spot_price_eur_per_mwh": spot,
                "contracts": [{"hedge_type": "cfd", "strike_eur_per_mwh": 70.0}],
            }
        )
        assert single_cfd["cashflow_reconciled"] is True
        assert single_cfd["total_hedged_revenue_eur"] == pytest.approx(
            48.0 * 10.0 * 70.0
        )

    def test_full_year_8760h_exact_conservation_and_monthly_partial_bucket(
        self,
    ) -> None:
        gen_mw, spot = _synthetic_year_series(8760, dt_hours=1.0)
        capture = compute_renewable_capture_metrics(
            {"generation_mw": gen_mw, "spot_price_eur_per_mwh": spot, "dt_hours": 1.0}
        )
        assert capture["negative_streak_count"] > 0
        assert capture["capture_rate"] is not None
        assert capture["capture_rate"] < 1.0

        # Daily buckets (365 full days) with Two-Way CfD collar
        cfd_port = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen_mw,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 1.0,
                "hedge_type": "two_way_cfd",
                "strike_eur_per_mwh": 65.0,
                "collar_low_eur_per_mwh": 60.0,
                "collar_high_eur_per_mwh": 75.0,
                "negative_price_suspension_hours": 6.0,
                "bucket_steps": 24,
            }
        )
        assert cfd_port["n_buckets"] == 365
        assert cfd_port["has_partial_final_bucket"] is False
        assert cfd_port["variance_reduction_pct"] is not None
        assert cfd_port["variance_reduction_pct"] > 0.0
        assert cfd_port["cvar95_uplift_eur"] > 0.0
        assert cfd_port["cashflow_reconciled"] is True

        # 720h buckets (12 * 720 + 120 partial bucket) still conserves cashflow identically
        monthly = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen_mw,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 1.0,
                "contract_type": "pay_as_produced",
                "strike_eur_per_mwh": 65.0,
                "negative_price_rule": "suspend_on_streak",
                "bucket_steps": 720,
            }
        )
        assert monthly["n_buckets"] == 13
        assert monthly["has_partial_final_bucket"] is True
        assert monthly["cashflow_reconciled"] is True
        assert math.fsum(monthly["hedged_bucket_cashflows_eur"]) == pytest.approx(
            monthly["total_hedged_revenue_eur"], rel=1e-12
        )

    def test_full_year_35040_15min_mtu_exact_conservation(self) -> None:
        gen_mw, spot = _synthetic_year_series(35040, dt_hours=0.25)
        ppa = settle_ppa_contract(
            {
                "generation_mw": gen_mw,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 0.25,
                "strike_eur_per_mwh": 68.0,
                "contract_type": "baseload",
                "baseload_mw": 6.0,
                "negative_price_rule": "suspend_on_streak",
                "suspension_streak_hours": 6.0,
            }
        )
        assert ppa["cashflow_reconciled"] is True
        assert ppa["suspended_steps_count"] > 0

        port = evaluate_ppa_hedging_portfolio(
            {
                "generation_mw": gen_mw,
                "spot_price_eur_per_mwh": spot,
                "dt_hours": 0.25,
                "strike_eur_per_mwh": 68.0,
                "contract_type": "pay_as_produced",
                "hedge_ratio": 0.85,
                "bucket_steps": 96,
            }
        )
        assert port["n_steps"] == 35040
        assert port["n_buckets"] == 365
        assert port["has_partial_final_bucket"] is False
        assert port["variance_reduction_pct"] is not None
        assert port["variance_reduction_pct"] > 0.0
        assert port["cvar95_uplift_eur"] > 0.0
        assert port["cashflow_reconciled"] is True


# ---------------------------------------------------------------------------
# 5. Adversarial Input Boundary Validation
# ---------------------------------------------------------------------------
class TestAdversarialValidation:
    @pytest.mark.parametrize(
        "bad_val", [math.nan, math.inf, -math.inf, True, False, "5"]
    )
    def test_rejects_nan_inf_bool_and_non_numeric_values(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [bad_val, 1.0],
                    "spot_price_eur_per_mwh": [50.0, 50.0],
                }
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {"generation_mw": [1.0, 1.0], "spot_price_eur_per_mwh": [bad_val, 50.0]}
            )
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {
                    "generation_mw": [1.0],
                    "spot_price_eur_per_mwh": [50.0],
                    "strike_eur_per_mwh": bad_val,
                    "contract_type": "pay_as_produced",
                }
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [1.0],
                    "spot_price_eur_per_mwh": [50.0],
                    "dt_hours": bad_val,
                }
            )

    def test_rejects_non_dict_empty_negative_and_mismatched_series(self) -> None:
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics("not-a-dict")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {"generation_mw": [], "spot_price_eur_per_mwh": []}
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {"generation_mw": "123", "spot_price_eur_per_mwh": [1.0]}
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {"generation_mw": [-0.1, 1.0], "spot_price_eur_per_mwh": [50.0, 50.0]}
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [50.0],
                }
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [1.0],
                    "generation_kw": [1000.0],
                    "spot_price_eur_per_mwh": [50.0],
                }
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics({"spot_price_eur_per_mwh": [50.0]})
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [1.0],
                    "spot_price_eur_per_mwh": [50.0],
                    "dt_hours": 0.0,
                }
            )
        with pytest.raises(ValueError):
            compute_renewable_capture_metrics(
                {
                    "generation_mw": [1.0],
                    "spot_price_eur_per_mwh": [50.0],
                    "suspension_streak_hours": 0.0,
                }
            )

    def test_rejects_invalid_ppa_terms(self) -> None:
        base: dict[str, Any] = {
            "generation_mw": [5.0, 5.0],
            "spot_price_eur_per_mwh": [50.0, 60.0],
            "strike_eur_per_mwh": 70.0,
        }
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {"generation_mw": [5.0], "spot_price_eur_per_mwh": [50.0]}
            )
        with pytest.raises(ValueError):
            settle_ppa_contract({**base, "contract_type": "invalid"})
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {
                    **base,
                    "contract_type": "pay_as_produced",
                    "negative_price_rule": "bogus",
                }
            )
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {**base, "contract_type": "pay_as_produced", "hedge_ratio": 1.2}
            )
        with pytest.raises(ValueError):
            settle_ppa_contract({**base, "contract_type": "baseload"})
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {**base, "contract_type": "baseload", "baseload_mw": -1.0}
            )
        with pytest.raises(ValueError):
            settle_ppa_contract({**base, "contract_type": "shaped"})
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {**base, "contract_type": "shaped", "contracted_mw": [1.0]}
            )
        with pytest.raises(ValueError):
            settle_ppa_contract({**base, "contract_type": "pay_as_nominated"})
        with pytest.raises(ValueError):
            settle_ppa_contract(
                {
                    **base,
                    "contract_type": "pay_as_nominated",
                    "nominated_mw": [-1.0, 2.0],
                }
            )
        # suspension_streak_hours=None is valid in settle_ppa_contract
        ok = settle_ppa_contract(
            {
                **base,
                "contract_type": "pay_as_produced",
                "negative_price_rule": "suspend_on_streak",
                "suspension_streak_hours": None,
            }
        )
        assert ok["suspended_steps_count"] == 0

    def test_rejects_invalid_cfd_collar_and_deemed_params(self) -> None:
        base: dict[str, Any] = {
            "generation_mw": [5.0, 5.0],
            "spot_price_eur_per_mwh": [50.0, 60.0],
            "strike_eur_per_mwh": 70.0,
        }
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {"generation_mw": [5.0], "spot_price_eur_per_mwh": [50.0]}
            )
        # collar_low > collar_high
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "collar_low_eur_per_mwh": 85.0,
                    "collar_high_eur_per_mwh": 65.0,
                }
            )
        # collar_low > strike
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "collar_low_eur_per_mwh": 75.0,
                    "collar_high_eur_per_mwh": 85.0,
                }
            )
        # strike > collar_high
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "collar_low_eur_per_mwh": 50.0,
                    "collar_high_eur_per_mwh": 65.0,
                }
            )
        # both deemed_generation_mwh and reference_capacity_factor
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "deemed_generation_mwh": [5.0, 5.0],
                    "reference_capacity_factor": 0.5,
                    "installed_capacity_mw": 10.0,
                }
            )
        # reference_capacity_factor without installed_capacity_mw
        with pytest.raises(ValueError):
            settle_two_way_cfd({**base, "reference_capacity_factor": 0.5})
        # reference_capacity_factor > 1.0 (scalar and series)
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "installed_capacity_mw": 10.0,
                    "reference_capacity_factor": 1.1,
                }
            )
        with pytest.raises(ValueError):
            settle_two_way_cfd(
                {
                    **base,
                    "installed_capacity_mw": 10.0,
                    "reference_capacity_factor": [0.5, 1.05],
                }
            )

    def test_rejects_invalid_portfolio_params(self) -> None:
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "merchant_cashflows_eur": [10.0, 20.0],
                    "hedged_cashflows_eur": [15.0, 15.0],
                    "confidence_level": 1.0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "merchant_cashflows_eur": [10.0, 20.0],
                    "hedged_cashflows_eur": [15.0, 15.0],
                    "bucket_steps": 3,
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "merchant_cashflows_eur": [10.0, 20.0],
                    "hedged_cashflows_eur": [15.0, 15.0],
                    "bucket_steps": True,
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "merchant_cashflows_eur": [10.0, 20.0],
                    "hedged_cashflows_eur": [15.0, 15.0],
                    "bucket_steps": 0,
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "merchant_cashflows_eur": [10.0],
                    "hedged_cashflows_eur": [10.0],
                    "generation_mw": [1.0],
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio({"bucket_steps": 1})
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [50.0, 60.0],
                    "hedge_type": "invalid",
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [50.0, 60.0],
                    "contracts": [],
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [50.0, 60.0],
                    "contracts": [{"hedge_type": "bad"}],
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [50.0, 60.0],
                    "contracts": [
                        {
                            "hedge_type": "ppa",
                            "contract_type": "pay_as_produced",
                            "strike_eur_per_mwh": 70.0,
                        },
                        {"hedge_type": "bad"},
                    ],
                }
            )
        with pytest.raises(ValueError):
            evaluate_ppa_hedging_portfolio(
                {
                    "generation_mw": [1.0, 2.0],
                    "spot_price_eur_per_mwh": [-10.0, 60.0],
                    "contracts": [
                        {
                            "hedge_type": "ppa",
                            "contract_type": "pay_as_produced",
                            "strike_eur_per_mwh": 70.0,
                            "negative_price_rule": "curtail_on_negative",
                        },
                        {
                            "hedge_type": "two_way_cfd",
                            "strike_eur_per_mwh": 70.0,
                        },
                    ],
                }
            )
