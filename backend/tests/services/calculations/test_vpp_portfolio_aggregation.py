"""Tests for ENTSO-E / IEEE 2030.5 VPP portfolio aggregation calculation engine."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from app.services.calculations.vpp_portfolio_aggregation import (
    DEFAULT_ENTSOE_PRODUCT_SPECS,
    VALID_ASSET_TYPES,
    calculate_portfolio_firm_capacity,
    dispatch_vpp_activation,
    evaluate_vpp_portfolio,
    screen_entsoe_prequalification,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_asset(
    asset_id: str,
    *,
    asset_type: str = "bess",
    p_max_kw: float = 100.0,
    availability_prob: float = 0.95,
    ramp_kw_per_min: float = 200.0,
    response_time_s: float = 5.0,
    max_duration_hours: float = 2.0,
    marginal_activation_cost_eur_per_kwh: float = 0.05,
    co2_kg_per_kwh: float | None = 0.0,
) -> dict[str, Any]:
    asset: dict[str, Any] = {
        "asset_id": asset_id,
        "asset_type": asset_type,
        "p_max_kw": p_max_kw,
        "availability_prob": availability_prob,
        "ramp_kw_per_min": ramp_kw_per_min,
        "response_time_s": response_time_s,
        "max_duration_hours": max_duration_hours,
        "marginal_activation_cost_eur_per_kwh": marginal_activation_cost_eur_per_kwh,
    }
    if co2_kg_per_kwh is not None:
        asset["co2_kg_per_kwh"] = co2_kg_per_kwh
    return asset


def _brute_force_firm_capacity(
    assets: list[dict[str, Any]],
    alpha: float,
) -> tuple[float, float]:
    """Independent 2^N brute-force enumeration reference using math.fsum."""
    n = len(assets)
    dist: dict[float, list[float]] = {}
    for mask in range(1 << n):
        caps: list[float] = []
        prob = 1.0
        for i in range(n):
            p = float(assets[i]["availability_prob"])
            if (mask >> i) & 1:
                caps.append(float(assets[i]["p_max_kw"]))
                prob *= p
            else:
                prob *= 1.0 - p
        if prob > 0.0:
            total_cap = math.fsum(caps)
            dist.setdefault(total_cap, []).append(prob)

    outcomes = sorted(
        ((cap, math.fsum(masses)) for cap, masses in dist.items()),
        key=lambda item: item[0],
        reverse=True,
    )
    for idx in range(len(outcomes)):
        tail = math.fsum(outcomes[j][1] for j in range(idx + 1))
        if tail >= alpha:
            return outcomes[idx][0], min(1.0, tail)
    return 0.0, 1.0


def _brute_force_survival_prob(
    assets: list[dict[str, Any]],
    threshold_kw: float,
) -> float:
    """Exact P(X >= threshold_kw) via 2^N brute-force enumeration."""
    n = len(assets)
    qualifying_probs: list[float] = []
    for mask in range(1 << n):
        caps: list[float] = []
        prob = 1.0
        for i in range(n):
            p = float(assets[i]["availability_prob"])
            if (mask >> i) & 1:
                caps.append(float(assets[i]["p_max_kw"]))
                prob *= p
            else:
                prob *= 1.0 - p
        if prob > 0.0 and math.fsum(caps) >= threshold_kw - 1e-12:
            qualifying_probs.append(prob)
    return math.fsum(qualifying_probs)


def _binomial_survival(n: int, k_min: int, p: float) -> float:
    """Exact P(Binomial(n, p) >= k_min) using math.comb and math.fsum."""
    terms = [
        math.comb(n, k) * (p**k) * ((1.0 - p) ** (n - k)) for k in range(k_min, n + 1)
    ]
    return math.fsum(terms)


def _scale_tol(scale: float) -> float:
    return max(1e-12, 1e-9 * abs(scale))


# ---------------------------------------------------------------------------
# Pillar 1: Exact Probabilistic Firm Capacity, N-k & Pooling Gain
# ---------------------------------------------------------------------------
class TestFirmCapacityAndReliability:
    def test_exact_vs_bruteforce_all_asset_types(self) -> None:
        asset_types = sorted(VALID_ASSET_TYPES)
        assets = [
            _make_asset(
                f"der-{i}",
                asset_type=asset_types[i],
                p_max_kw=float(50 + 35 * i),
                availability_prob=0.80 + 0.02 * i,
            )
            for i in range(len(asset_types))
        ]
        for alpha in (0.50, 0.90, 0.95, 0.99, 0.999):
            res = calculate_portfolio_firm_capacity(assets, confidence_level=alpha)
            bf_firm, bf_prob = _brute_force_firm_capacity(assets, alpha)
            assert res["method"] == "exact"
            assert res["quantization_bins"] is None
            assert res["firm_capacity_kw"] == pytest.approx(bf_firm, abs=1e-9)
            assert res["achieved_confidence"] == pytest.approx(bf_prob, abs=1e-12)
            assert res["achieved_confidence"] >= alpha

    @pytest.mark.parametrize("n_assets", [1, 2, 5, 10, 12])
    def test_exact_vs_bruteforce_random_heterogeneous(self, n_assets: int) -> None:
        rng = random.Random(23900 + n_assets)
        assets = [
            _make_asset(
                f"a-{i}",
                p_max_kw=round(rng.uniform(25.0, 500.0), 1),
                availability_prob=round(rng.uniform(0.60, 0.98), 3),
            )
            for i in range(n_assets)
        ]
        for alpha in (0.85, 0.95, 0.99):
            res = calculate_portfolio_firm_capacity(assets, confidence_level=alpha)
            bf_firm, bf_prob = _brute_force_firm_capacity(assets, alpha)
            assert res["method"] == "exact"
            assert res["firm_capacity_kw"] == pytest.approx(bf_firm, abs=1e-9)
            assert res["achieved_confidence"] == pytest.approx(bf_prob, abs=1e-12)

    def test_exact_limit_16_stochastic_assets(self) -> None:
        # 16 identical assets -> analytical Binomial check + exact solver path.
        assets = [
            _make_asset(f"bess-{i}", p_max_kw=100.0, availability_prob=0.90)
            for i in range(16)
        ]
        res = calculate_portfolio_firm_capacity(assets, confidence_level=0.95)
        assert res["method"] == "exact"
        assert res["stochastic_asset_count"] == 16
        # Find analytical k_star
        expected_k = max(
            k for k in range(17) if _binomial_survival(16, k, 0.90) >= 0.95
        )
        assert res["firm_capacity_kw"] == pytest.approx(expected_k * 100.0, abs=1e-9)
        assert res["achieved_confidence"] == pytest.approx(
            _binomial_survival(16, expected_k, 0.90), abs=1e-12
        )

    def test_exact_limit_16_distinct_capacities(self) -> None:
        # 16 powers of 2 -> 65,536 distinct subset sums.
        assets = [
            _make_asset(f"p2-{i}", p_max_kw=float(1 << i), availability_prob=0.92)
            for i in range(16)
        ]
        res = calculate_portfolio_firm_capacity(assets, confidence_level=0.95)
        assert res["method"] == "exact"
        assert res["total_installed_kw"] == pytest.approx(65535.0, abs=1e-9)
        assert res["achieved_confidence"] >= 0.95
        assert 0.0 < res["firm_capacity_kw"] < res["expected_capacity_kw"]

    def test_deterministic_and_zero_capacity_assets(self) -> None:
        assets = [
            _make_asset("certain-1", p_max_kw=250.0, availability_prob=1.0),
            _make_asset("certain-2", p_max_kw=150.0, availability_prob=1.0),
            _make_asset("zero-1", p_max_kw=0.0, availability_prob=0.80),
        ]
        res = calculate_portfolio_firm_capacity(assets, confidence_level=0.99)
        assert res["method"] == "exact"
        assert res["stochastic_asset_count"] == 0
        assert res["total_installed_kw"] == pytest.approx(400.0)
        assert res["expected_capacity_kw"] == pytest.approx(400.0)
        assert res["capacity_std_kw"] == pytest.approx(0.0)
        assert res["firm_capacity_kw"] == pytest.approx(400.0)
        assert res["achieved_confidence"] == pytest.approx(1.0)
        assert res["firm_capacity_ratio"] == pytest.approx(1.0)
        assert res["pooling_gain_kw"] == pytest.approx(0.0)

    def test_all_zero_capacity_portfolio(self) -> None:
        assets = [_make_asset("z1", p_max_kw=0.0, availability_prob=0.9)]
        res = calculate_portfolio_firm_capacity(assets, confidence_level=0.95)
        assert res["total_installed_kw"] == 0.0
        assert res["firm_capacity_kw"] == 0.0
        assert res["firm_capacity_ratio"] == 0.0
        assert res["achieved_confidence"] == 1.0
        assert res["pooling_gain_kw"] == 0.0
        assert res["n_minus_1_kw"] == 0.0
        assert res["n_minus_2_kw"] == 0.0

    def test_positive_and_negative_pooling_gain(self) -> None:
        # 10 assets with p=0.90 < alpha=0.95 -> standalone=0, pooled=700 -> +700 kW gain
        pool_assets = [
            _make_asset(f"b-{i}", p_max_kw=100.0, availability_prob=0.90)
            for i in range(10)
        ]
        res = calculate_portfolio_firm_capacity(pool_assets, confidence_level=0.95)
        assert res["standalone_firm_capacity_sum_kw"] == pytest.approx(0.0)
        assert res["firm_capacity_kw"] == pytest.approx(700.0)
        assert res["pooling_gain_kw"] == pytest.approx(700.0)

        # 2 assets with p=0.96 >= alpha=0.95 -> standalone=200, pooled=100 -> -100 kW
        pair_assets = [
            _make_asset("p-1", p_max_kw=100.0, availability_prob=0.96),
            _make_asset("p-2", p_max_kw=100.0, availability_prob=0.96),
        ]
        res_pair = calculate_portfolio_firm_capacity(pair_assets, confidence_level=0.95)
        assert res_pair["standalone_firm_capacity_sum_kw"] == pytest.approx(200.0)
        assert res_pair["firm_capacity_kw"] == pytest.approx(100.0)
        assert res_pair["pooling_gain_kw"] == pytest.approx(-100.0)

    def test_n_minus_1_and_n_minus_2_derating(self) -> None:
        single = [_make_asset("s1", p_max_kw=500.0)]
        r1 = calculate_portfolio_firm_capacity(single)
        assert r1["n_minus_1_kw"] == 0.0
        assert r1["n_minus_2_kw"] == 0.0

        pair = [_make_asset("s1", p_max_kw=500.0), _make_asset("s2", p_max_kw=200.0)]
        r2 = calculate_portfolio_firm_capacity(pair)
        assert r2["n_minus_1_kw"] == pytest.approx(200.0)
        assert r2["n_minus_2_kw"] == 0.0

        fleet = [
            _make_asset("s1", p_max_kw=500.0),
            _make_asset("s2", p_max_kw=300.0),
            _make_asset("s3", p_max_kw=200.0),
            _make_asset("s4", p_max_kw=100.0),
        ]
        r4 = calculate_portfolio_firm_capacity(fleet)
        assert r4["total_installed_kw"] == pytest.approx(1100.0)
        assert r4["n_minus_1_kw"] == pytest.approx(600.0)
        assert r4["n_minus_2_kw"] == pytest.approx(300.0)

    def test_quantized_dp_for_large_portfolio_and_determinism(self) -> None:
        # 25 identical assets -> exact Binomial survival known analytically
        n = 25
        cap = 120.0
        p = 0.88
        assets = [
            _make_asset(f"u-{i}", p_max_kw=cap, availability_prob=p) for i in range(n)
        ]
        for alpha in (0.90, 0.95, 0.99):
            res1 = calculate_portfolio_firm_capacity(assets, confidence_level=alpha)
            res2 = calculate_portfolio_firm_capacity(assets, confidence_level=alpha)
            assert res1 == res2  # 100% deterministic
            assert res1["method"] == "quantized_dp"
            assert res1["quantization_bins"] == 2000

            exact_k = max(
                k for k in range(n + 1) if _binomial_survival(n, k, p) >= alpha
            )
            exact_firm = exact_k * cap
            # Conservative lower bound: never overstates firm capacity
            assert res1["firm_capacity_kw"] <= exact_firm + _scale_tol(exact_firm)
            # True analytical survival probability at returned P_firm must be >= alpha
            needed_units = math.ceil((res1["firm_capacity_kw"] - 1e-12) / cap)
            assert _binomial_survival(n, needed_units, p) >= alpha
            # Tightness check on 2000 bins
            assert res1["firm_capacity_kw"] >= exact_firm * 0.97

    def test_quantized_dp_provable_lower_bound_across_random_heterogeneous(
        self,
    ) -> None:
        rng = random.Random(23901)
        for trial in range(25):
            n = rng.randint(6, 10)
            assets = [
                _make_asset(
                    f"h-{i}",
                    p_max_kw=rng.uniform(13.7, 487.3),
                    availability_prob=rng.uniform(0.65, 0.97),
                )
                for i in range(n)
            ]
            alpha = rng.choice([0.80, 0.90, 0.95, 0.99])
            exact = calculate_portfolio_firm_capacity(
                assets, confidence_level=alpha, exact_limit=16
            )
            dp = calculate_portfolio_firm_capacity(
                assets,
                confidence_level=alpha,
                exact_limit=0,
                quantization_bins=2000,
            )
            assert exact["method"] == "exact"
            assert dp["method"] == "quantized_dp"
            assert dp["firm_capacity_kw"] <= exact["firm_capacity_kw"] + _scale_tol(
                exact["firm_capacity_kw"]
            )
            true_prob = _brute_force_survival_prob(assets, dp["firm_capacity_kw"])
            assert true_prob >= alpha - 1e-12, f"Trial {trial} violated lower bound"

    def test_quantized_dp_extreme_coarse_grid_returns_zero_safely(self) -> None:
        # 20 equal assets on 1 bin -> each asset floors to 0 -> safely returns 0.0, 1.0
        assets = [
            _make_asset(f"c-{i}", p_max_kw=50.0, availability_prob=0.9)
            for i in range(20)
        ]
        res = calculate_portfolio_firm_capacity(
            assets, confidence_level=0.95, quantization_bins=1
        )
        assert res["method"] == "quantized_dp"
        assert res["firm_capacity_kw"] == 0.0
        assert res["achieved_confidence"] == 1.0


# ---------------------------------------------------------------------------
# Pillar 2: ENTSO-E Market Prequalification Screening (FCR / aFRR / mFRR)
# ---------------------------------------------------------------------------
class TestEntsoePrequalification:
    def test_standard_fcr_afrr_mfrr_heterogeneous_fleet(self) -> None:
        assets = [
            # Fast BESS: qualifies for FCR (full 500 kW), aFRR, mFRR
            _make_asset(
                "bess-fast",
                asset_type="bess",
                p_max_kw=500.0,
                availability_prob=0.99,
                ramp_kw_per_min=2000.0,
                response_time_s=2.0,
                max_duration_hours=2.0,
            ),
            # Short-duration flywheel/BESS: qualifies for FCR (0.3h >= 0.25h), fails aFRR/mFRR duration
            _make_asset(
                "bess-short",
                asset_type="bess",
                p_max_kw=300.0,
                availability_prob=0.99,
                ramp_kw_per_min=1500.0,
                response_time_s=1.0,
                max_duration_hours=0.30,
            ),
            # Ramp-limited CHP: response 10s (<=30s), ramp 600 kW/min -> in 20s delivers 200 kW (of 800 kW) for FCR
            _make_asset(
                "chp-ramp",
                asset_type="chp",
                p_max_kw=800.0,
                availability_prob=0.99,
                ramp_kw_per_min=600.0,
                response_time_s=10.0,
                max_duration_hours=4.0,
            ),
            # Slow genset: response 120s -> fails FCR latency (>30s), qualifies aFRR & mFRR
            _make_asset(
                "genset-slow",
                asset_type="genset",
                p_max_kw=1200.0,
                availability_prob=0.99,
                ramp_kw_per_min=600.0,
                response_time_s=120.0,
                max_duration_hours=6.0,
            ),
        ]

        res = screen_entsoe_prequalification(assets, confidence_level=0.95)
        assert set(res["products"].keys()) == {"fcr", "afrr", "mfrr"}

        fcr = res["products"]["fcr"]
        fcr_by_id = {row["asset_id"]: row for row in fcr["asset_results"]}
        assert fcr_by_id["bess-fast"]["deliverable_kw"] == pytest.approx(500.0)
        assert fcr_by_id["bess-fast"]["primary_bottleneck"] is None
        assert fcr_by_id["bess-short"]["deliverable_kw"] == pytest.approx(300.0)
        # CHP: 600 kW/min * (30 - 10)/60 = 200 kW
        assert fcr_by_id["chp-ramp"]["deliverable_kw"] == pytest.approx(200.0)
        assert fcr_by_id["chp-ramp"]["ramp_limited"] is True
        assert fcr_by_id["chp-ramp"]["bottlenecks"] == ["ramp"]
        assert fcr_by_id["genset-slow"]["deliverable_kw"] == 0.0
        assert fcr_by_id["genset-slow"]["eligible"] is False
        assert fcr_by_id["genset-slow"]["primary_bottleneck"] == "latency"
        assert fcr["deliverable_capacity_kw"] == pytest.approx(1000.0)
        assert fcr["prequalified"] is True
        assert fcr["eligible_asset_count"] == 3
        assert fcr["ineligible_asset_count"] == 1

        afrr = res["products"]["afrr"]
        afrr_by_id = {row["asset_id"]: row for row in afrr["asset_results"]}
        assert afrr_by_id["bess-short"]["deliverable_kw"] == 0.0
        assert afrr_by_id["bess-short"]["primary_bottleneck"] == "duration"
        # genset: 600 * (300-120)/60 = 1800 -> capped at p_max 1200 kW
        assert afrr_by_id["genset-slow"]["deliverable_kw"] == pytest.approx(1200.0)
        assert afrr["deliverable_capacity_kw"] == pytest.approx(2500.0)
        assert afrr["prequalified"] is True

        mfrr = res["products"]["mfrr"]
        assert mfrr["prequalified"] is True
        assert res["prequalified_products"] == ["fcr", "afrr", "mfrr"]
        assert res["max_prequalified_capacity_kw"] == pytest.approx(
            max(
                fcr["prequalified_capacity_kw"],
                afrr["prequalified_capacity_kw"],
                mfrr["prequalified_capacity_kw"],
            )
        )

    def test_prequalification_bottlenecks_bid_size_reliability_and_zero(self) -> None:
        # 1. Reliability + bid_size bottleneck: 1200 kW deliverable, but single asset p=0.80 < alpha=0.95 -> firm=0
        low_rel = [
            _make_asset(
                "single-unreliable",
                p_max_kw=1200.0,
                availability_prob=0.80,
                ramp_kw_per_min=5000.0,
                response_time_s=1.0,
                max_duration_hours=2.0,
            )
        ]
        r_rel = screen_entsoe_prequalification(low_rel, confidence_level=0.95)
        afrr_rel = r_rel["products"]["afrr"]
        assert afrr_rel["prequalified"] is False
        assert afrr_rel["prequalified_capacity_kw"] == 0.0
        assert "reliability" in afrr_rel["bottlenecks"]
        assert "bid_size" in afrr_rel["bottlenecks"]

        # 2. Pure latency failure (no eligible assets for FCR)
        slow_only = [
            _make_asset(
                "slow",
                p_max_kw=5000.0,
                availability_prob=0.99,
                ramp_kw_per_min=1000.0,
                response_time_s=60.0,
                max_duration_hours=2.0,
            )
        ]
        r_slow = screen_entsoe_prequalification(slow_only, confidence_level=0.95)
        assert r_slow["products"]["fcr"]["prequalified"] is False
        assert r_slow["products"]["fcr"]["primary_bottleneck"] == "latency"
        assert r_slow["products"]["afrr"]["prequalified"] is True

        # 3. Zero ramp window (response_time == full_activation_time) and zero capacity
        edge_assets = [
            _make_asset(
                "zero-window",
                p_max_kw=500.0,
                availability_prob=0.99,
                ramp_kw_per_min=5000.0,
                response_time_s=30.0,
                max_duration_hours=1.0,
            ),
            _make_asset(
                "empty",
                p_max_kw=0.0,
                availability_prob=0.99,
                ramp_kw_per_min=100.0,
                response_time_s=1.0,
                max_duration_hours=1.0,
            ),
        ]
        r_edge = screen_entsoe_prequalification(edge_assets, confidence_level=0.95)
        fcr_edge = r_edge["products"]["fcr"]
        assert fcr_edge["deliverable_capacity_kw"] == 0.0
        assert fcr_edge["prequalified"] is False
        by_id = {row["asset_id"]: row for row in fcr_edge["asset_results"]}
        assert by_id["zero-window"]["bottlenecks"] == ["ramp"]
        assert by_id["empty"]["bottlenecks"] == ["zero_capacity"]

    def test_custom_product_spec_partial_override_and_new_product(self) -> None:
        assets = [
            _make_asset(
                "bess-ler",
                p_max_kw=500.0,
                availability_prob=0.99,
                ramp_kw_per_min=3000.0,
                response_time_s=1.0,
                max_duration_hours=0.35,  # passes 0.25h standard FCR, fails 0.5h FCR-LER
            )
        ]
        res = screen_entsoe_prequalification(
            assets,
            confidence_level=0.95,
            product_specs={
                "fcr": {"min_duration_hours": 0.5},
                "dso_congestion": {
                    "max_response_time_s": 600.0,
                    "full_activation_time_s": 900.0,
                    "min_duration_hours": 0.25,
                    "min_bid_kw": 250.0,
                },
            },
        )
        assert res["products"]["fcr"]["prequalified"] is False
        assert res["products"]["fcr"]["spec"]["min_duration_hours"] == 0.5
        assert (
            res["products"]["fcr"]["spec"]["min_bid_kw"]
            == DEFAULT_ENTSOE_PRODUCT_SPECS["fcr"]["min_bid_kw"]
        )
        assert res["products"]["dso_congestion"]["prequalified"] is True
        assert res["products"]["dso_congestion"][
            "prequalified_capacity_kw"
        ] == pytest.approx(500.0)


# ---------------------------------------------------------------------------
# Pillar 3: Merit-Order Activation Dispatch, Dominance & Settlement
# ---------------------------------------------------------------------------
class TestMeritOrderDispatchAndSettlement:
    def test_ramp_trap_counterexample_merit_dominates_prorata(self) -> None:
        # Counterexample 1: cheap fast asset + expensive slow asset, rising request
        assets = [
            _make_asset(
                "cheap-fast",
                p_max_kw=100.0,
                ramp_kw_per_min=100.0 / 60.0,  # 100 kW/h
                max_duration_hours=10.0,
                marginal_activation_cost_eur_per_kwh=0.01,
            ),
            _make_asset(
                "exp-slow",
                p_max_kw=100.0,
                ramp_kw_per_min=10.0 / 60.0,  # 10 kW/h
                max_duration_hours=10.0,
                marginal_activation_cost_eur_per_kwh=0.50,
            ),
        ]
        res = dispatch_vpp_activation(
            assets,
            [100.0, 200.0],
            step_hours=1.0,
            activation_price_eur_per_kwh=0.30,
            capacity_price_eur_per_kw_h=0.05,
            penalty_eur_per_kwh=2.0,
            contracted_capacity_kw=150.0,
        )
        mo = res["merit_order"]
        pr = res["pro_rata"]
        assert mo["shortfall_energy_kwh"] <= pr["shortfall_energy_kwh"] + 1e-9
        assert mo["activation_cost_eur"] <= pr["activation_cost_eur"] + 1e-9
        assert (
            mo["total_cost_and_penalty_eur"] <= pr["total_cost_and_penalty_eur"] + 1e-9
        )
        assert mo["net_profit_eur"] >= pr["net_profit_eur"] - 1e-9
        assert mo["max_conservation_error_kw"] <= 1e-12

    def test_energy_trap_counterexample_merit_dominates_prorata(self) -> None:
        # Counterexample 2: cheap short-duration asset + expensive long-duration asset
        assets = [
            _make_asset(
                "cheap-short",
                p_max_kw=100.0,
                ramp_kw_per_min=1000.0,
                max_duration_hours=1.0,  # 100 kWh budget
                marginal_activation_cost_eur_per_kwh=0.01,
            ),
            _make_asset(
                "exp-long",
                p_max_kw=100.0,
                ramp_kw_per_min=1000.0,
                max_duration_hours=5.0,  # 500 kWh budget
                marginal_activation_cost_eur_per_kwh=0.50,
            ),
        ]
        res = dispatch_vpp_activation(
            assets,
            [100.0, 120.0],
            step_hours=1.0,
            activation_price_eur_per_kwh=0.20,
            penalty_eur_per_kwh=2.0,
        )
        mo = res["merit_order"]
        pr = res["pro_rata"]
        assert mo["shortfall_energy_kwh"] == pytest.approx(0.0, abs=1e-9)
        assert pr["shortfall_energy_kwh"] == pytest.approx(0.0, abs=1e-9)
        assert mo["activation_cost_eur"] < pr["activation_cost_eur"]
        assert mo["activation_cost_eur"] == pytest.approx(61.0, abs=1e-9)
        assert res["comparison"]["activation_cost_savings_eur"] > 0.0

    def test_cheap_slow_ramp_counterexample_dominance(self) -> None:
        # Counterexample 3: cheap slow asset + marginally costlier fast asset
        assets = [
            _make_asset(
                "cheap-slow",
                p_max_kw=100.0,
                ramp_kw_per_min=10.0 / 60.0,
                max_duration_hours=5.0,
                marginal_activation_cost_eur_per_kwh=0.49,
            ),
            _make_asset(
                "exp-fast",
                p_max_kw=100.0,
                ramp_kw_per_min=100.0 / 60.0,
                max_duration_hours=5.0,
                marginal_activation_cost_eur_per_kwh=0.50,
            ),
        ]
        res = dispatch_vpp_activation(
            assets,
            [10.0, 200.0],
            step_hours=1.0,
            penalty_eur_per_kwh=0.0,
        )
        mo = res["merit_order"]
        pr = res["pro_rata"]
        assert mo["shortfall_energy_kwh"] <= pr["shortfall_energy_kwh"] + 1e-9
        assert mo["activation_cost_eur"] <= pr["activation_cost_eur"] + 1e-9
        assert (
            mo["total_cost_and_penalty_eur"] <= pr["total_cost_and_penalty_eur"] + 1e-9
        )

    def test_event_energy_recovery_between_distinct_events(self) -> None:
        # Single asset with 100 kWh budget; two separate 1-hour 100 kW events separated by 0 kW
        assets = [
            _make_asset(
                "bess-1h",
                p_max_kw=100.0,
                ramp_kw_per_min=1000.0,
                max_duration_hours=1.0,
                marginal_activation_cost_eur_per_kwh=0.05,
            )
        ]
        res = dispatch_vpp_activation(
            assets,
            [100.0, 0.0, 100.0],
            step_hours=1.0,
            enforce_energy_limits=True,
        )
        assert res["event_count"] == 2
        assert res["merit_order"]["delivered_energy_kwh"] == pytest.approx(200.0)
        assert res["merit_order"]["shortfall_energy_kwh"] == pytest.approx(0.0)

        # Without idle gap (single 2-hour event): second step is energy-exhausted
        res_contig = dispatch_vpp_activation(
            assets,
            [100.0, 100.0],
            step_hours=1.0,
            enforce_energy_limits=True,
        )
        assert res_contig["event_count"] == 1
        assert res_contig["merit_order"]["delivered_energy_kwh"] == pytest.approx(100.0)
        assert res_contig["merit_order"]["shortfall_energy_kwh"] == pytest.approx(100.0)

    def test_outage_multipliers_ramp_down_clipping_and_series_prices(self) -> None:
        assets = [
            _make_asset(
                "cheap-clean",
                p_max_kw=200.0,
                ramp_kw_per_min=20.0 / 60.0,  # 20 kW/h -> triggers ramp-down clipping
                max_duration_hours=10.0,
                marginal_activation_cost_eur_per_kwh=0.05,
                co2_kg_per_kwh=0.0,
            ),
            _make_asset(
                "cheap-dirty",
                p_max_kw=200.0,
                ramp_kw_per_min=500.0,
                max_duration_hours=10.0,
                marginal_activation_cost_eur_per_kwh=0.05,  # tie broken by lower CO2
                co2_kg_per_kwh=0.45,
            ),
            _make_asset(
                "expensive",
                p_max_kw=200.0,
                ramp_kw_per_min=500.0,
                max_duration_hours=10.0,
                marginal_activation_cost_eur_per_kwh=0.40,
                co2_kg_per_kwh=0.80,
            ),
        ]
        # Step 0: cheap-clean delivers 20 kW (ramp limit); Step 1: request drops to 5 kW
        # Step 2: cheap-dirty suffers full outage (0.0 multiplier)
        res = dispatch_vpp_activation(
            assets,
            [20.0, 5.0, 250.0, 0.0],
            step_hours=1.0,
            availability_multipliers={
                "cheap-dirty": [1.0, 1.0, 0.0, 1.0],
                "cheap-clean": [1.0, 1.0, 0.5, 1.0],
            },
            activation_price_eur_per_kwh=[0.20, 0.25, 0.30, 0.15],
            capacity_price_eur_per_kw_h=[0.01, 0.02, 0.03, 0.01],
            penalty_eur_per_kwh=[1.0, 1.0, 1.5, 1.0],
            contracted_capacity_kw=300.0,
            include_timeseries=True,
        )
        mo = res["merit_order"]
        # Tie-break prefers cheap-clean at step 0
        assert mo["asset_delivered_kw"]["cheap-clean"][0] == pytest.approx(20.0)
        assert mo["asset_delivered_kw"]["cheap-dirty"][0] == pytest.approx(0.0)
        # Step 1: exact conservation (no over-delivery despite slow ramp-down)
        assert mo["delivered_kw"][1] == pytest.approx(5.0)
        assert mo["shortfall_kw"][1] == pytest.approx(0.0)
        # Step 2: cheap-dirty is out -> 0.0 kW
        assert mo["asset_delivered_kw"]["cheap-dirty"][2] == pytest.approx(0.0)
        assert mo["max_conservation_error_kw"] <= 1e-12
        # Settlement identity
        expected_profit = math.fsum(
            [
                mo["capacity_revenue_eur"],
                mo["activation_revenue_eur"],
                -mo["activation_cost_eur"],
                -mo["non_delivery_penalty_eur"],
            ]
        )
        assert mo["net_profit_eur"] == pytest.approx(expected_profit, abs=1e-12)

    def test_all_zero_request_and_no_timeseries_option(self) -> None:
        assets = [_make_asset("a1", p_max_kw=100.0, availability_prob=0.98)]
        res = dispatch_vpp_activation(
            assets,
            [0.0, 0.0, 0.0, 0.0],
            step_hours=0.25,
            capacity_price_eur_per_kw_h=0.10,
            include_timeseries=False,
        )
        assert res["event_count"] == 0
        assert res["horizon_hours"] == pytest.approx(1.0)
        assert res["contracted_capacity_kw"] == pytest.approx(100.0)
        mo = res["merit_order"]
        assert mo["delivery_rate"] == pytest.approx(1.0)
        assert mo["capacity_revenue_eur"] == pytest.approx(10.0)
        assert mo["net_profit_eur"] == pytest.approx(10.0)
        assert "delivered_kw" not in mo
        assert "asset_delivered_kw" not in mo

    def test_200_randomized_fuzz_trials_merit_order_dominance(self) -> None:
        rng = random.Random(239_2026)
        asset_types = sorted(VALID_ASSET_TYPES)
        for trial in range(200):
            n_assets = rng.randint(2, 8)
            n_steps = rng.randint(2, 16)
            step_hours = rng.choice([0.25, 0.5, 1.0])
            enforce_ramp = rng.choice([True, False])
            enforce_energy = rng.choice([True, False])

            assets = [
                _make_asset(
                    f"der-{i}",
                    asset_type=rng.choice(asset_types),
                    p_max_kw=round(rng.uniform(10.0, 500.0), 2),
                    availability_prob=round(rng.uniform(0.75, 1.0), 3),
                    ramp_kw_per_min=round(rng.uniform(0.5, 50.0), 2),
                    response_time_s=round(rng.uniform(1.0, 120.0), 1),
                    max_duration_hours=round(rng.uniform(0.5, 8.0), 2),
                    marginal_activation_cost_eur_per_kwh=round(
                        rng.uniform(-0.05, 0.60), 4
                    ),
                    co2_kg_per_kwh=round(rng.uniform(0.0, 0.7), 3),
                )
                for i in range(n_assets)
            ]
            total_cap = math.fsum(a["p_max_kw"] for a in assets)
            requests = [
                0.0
                if rng.random() < 0.20
                else round(rng.uniform(0.0, total_cap * 1.15), 2)
                for _ in range(n_steps)
            ]
            avail_mults: dict[str, list[float]] = {
                a["asset_id"]: [
                    0.0 if rng.random() < 0.1 else round(rng.uniform(0.5, 1.0), 2)
                    for _ in range(n_steps)
                ]
                for a in assets
            }
            act_price = round(rng.uniform(0.05, 0.50), 3)
            cap_price = round(rng.uniform(0.0, 0.10), 3)
            penalty = round(rng.uniform(0.0, 3.0), 3)

            res = dispatch_vpp_activation(
                assets,
                requests,
                step_hours=step_hours,
                availability_multipliers=avail_mults,
                activation_price_eur_per_kwh=act_price,
                capacity_price_eur_per_kw_h=cap_price,
                penalty_eur_per_kwh=penalty,
                contracted_capacity_kw=total_cap * 0.7,
                enforce_ramp_limits=enforce_ramp,
                enforce_energy_limits=enforce_energy,
                include_timeseries=True,
            )

            mo = res["merit_order"]
            pr = res["pro_rata"]
            e_scale = max(res["requested_energy_kwh"], 1.0)
            c_scale = max(
                abs(pr["activation_cost_eur"]),
                abs(mo["activation_cost_eur"]),
                abs(pr["total_cost_and_penalty_eur"]),
                1.0,
            )

            assert mo["activation_cost_eur"] <= pr["activation_cost_eur"] + _scale_tol(
                c_scale
            ), f"trial {trial}: merit activation cost exceeded pro-rata"
            assert mo["shortfall_energy_kwh"] <= pr[
                "shortfall_energy_kwh"
            ] + _scale_tol(e_scale), f"trial {trial}: merit shortfall exceeded pro-rata"
            assert mo["delivered_energy_kwh"] >= pr[
                "delivered_energy_kwh"
            ] - _scale_tol(e_scale), (
                f"trial {trial}: merit delivered energy below pro-rata"
            )
            assert mo["total_cost_and_penalty_eur"] <= pr[
                "total_cost_and_penalty_eur"
            ] + _scale_tol(c_scale), (
                f"trial {trial}: merit total cost+penalty exceeded pro-rata"
            )
            assert mo["net_profit_eur"] >= pr["net_profit_eur"] - _scale_tol(
                max(c_scale, abs(mo["net_profit_eur"]), abs(pr["net_profit_eur"]))
            ), f"trial {trial}: merit net profit below pro-rata"

            # Verify conservation and physical constraints for both strategies
            for strat in (mo, pr):
                assert strat["max_conservation_error_kw"] <= _scale_tol(
                    max(total_cap, 1.0)
                )
                assert strat["delivered_energy_kwh"] + strat[
                    "shortfall_energy_kwh"
                ] == pytest.approx(res["requested_energy_kwh"], abs=_scale_tol(e_scale))
                expected_net = math.fsum(
                    [
                        strat["capacity_revenue_eur"],
                        strat["activation_revenue_eur"],
                        -strat["activation_cost_eur"],
                        -strat["non_delivery_penalty_eur"],
                    ]
                )
                assert strat["net_profit_eur"] == pytest.approx(
                    expected_net, abs=_scale_tol(max(abs(expected_net), c_scale))
                )

                # Per-asset availability, ramp-up, and per-event energy constraints
                for asset in assets:
                    aid = asset["asset_id"]
                    series = strat["asset_delivered_kw"][aid]
                    mults = avail_mults[aid]
                    ramp_step = asset["ramp_kw_per_min"] * step_hours * 60.0
                    max_e = asset["p_max_kw"] * asset["max_duration_hours"]
                    ev_e = 0.0
                    prev = 0.0
                    for t in range(n_steps):
                        val = series[t]
                        cap_t = asset["p_max_kw"] * mults[t]
                        assert val >= -1e-12
                        assert val <= cap_t + _scale_tol(max(cap_t, 1.0))
                        if requests[t] == 0.0:
                            assert val == 0.0
                            ev_e = 0.0
                            prev = 0.0
                        else:
                            if enforce_ramp:
                                assert val <= prev + ramp_step + _scale_tol(
                                    max(cap_t, ramp_step, 1.0)
                                )
                            ev_e += val * step_hours
                            if enforce_energy:
                                assert ev_e <= max_e + _scale_tol(max(max_e, 1.0))
                            prev = val

    @pytest.mark.parametrize(
        ("n_steps", "step_hours"),
        [
            (8_760, 1.0),
            (35_040, 0.25),
        ],
    )
    def test_large_scale_500mw_zero_drift_horizons(
        self, n_steps: int, step_hours: float
    ) -> None:
        # 500 MW VPP portfolio (500,000 kW total across 5 heterogeneous assets)
        assets = [
            _make_asset(
                "pv-curt-100mw",
                asset_type="pv_curtailable",
                p_max_kw=100_000.0,
                availability_prob=0.95,
                ramp_kw_per_min=50_000.0,
                max_duration_hours=24.0,
                marginal_activation_cost_eur_per_kwh=0.01,
                co2_kg_per_kwh=0.0,
            ),
            _make_asset(
                "bess-120mw",
                asset_type="bess",
                p_max_kw=120_000.0,
                availability_prob=0.98,
                ramp_kw_per_min=120_000.0,
                max_duration_hours=4.0,
                marginal_activation_cost_eur_per_kwh=0.04,
                co2_kg_per_kwh=0.02,
            ),
            _make_asset(
                "ev-fleet-80mw",
                asset_type="ev_fleet",
                p_max_kw=80_000.0,
                availability_prob=0.92,
                ramp_kw_per_min=40_000.0,
                max_duration_hours=6.0,
                marginal_activation_cost_eur_per_kwh=0.08,
                co2_kg_per_kwh=0.05,
            ),
            _make_asset(
                "chp-100mw",
                asset_type="chp",
                p_max_kw=100_000.0,
                availability_prob=0.96,
                ramp_kw_per_min=20_000.0,
                max_duration_hours=12.0,
                marginal_activation_cost_eur_per_kwh=0.14,
                co2_kg_per_kwh=0.35,
            ),
            _make_asset(
                "genset-100mw",
                asset_type="genset",
                p_max_kw=100_000.0,
                availability_prob=0.97,
                ramp_kw_per_min=25_000.0,
                max_duration_hours=12.0,
                marginal_activation_cost_eur_per_kwh=0.28,
                co2_kg_per_kwh=0.65,
            ),
        ]
        # Periodic 2-hour activation events followed by 2-hour recovery blocks
        block_steps = max(1, int(round(2.0 / step_hours)))
        requests = [
            0.0 if (t // block_steps) % 2 == 1 else (150_000.0 + (t % 7) * 55_000.0)
            for t in range(n_steps)
        ]

        res = dispatch_vpp_activation(
            assets,
            requests,
            step_hours=step_hours,
            activation_price_eur_per_kwh=0.18,
            capacity_price_eur_per_kw_h=0.015,
            penalty_eur_per_kwh=0.90,
            contracted_capacity_kw=400_000.0,
            include_timeseries=False,
        )

        assert res["step_count"] == n_steps
        assert res["horizon_hours"] == pytest.approx(8_760.0, abs=1e-9)

        mo = res["merit_order"]
        pr = res["pro_rata"]
        req_e = res["requested_energy_kwh"]
        assert mo["max_conservation_error_kw"] <= _scale_tol(500_000.0)
        assert pr["max_conservation_error_kw"] <= _scale_tol(500_000.0)
        assert mo["delivered_energy_kwh"] + mo["shortfall_energy_kwh"] == pytest.approx(
            req_e, abs=_scale_tol(req_e)
        )
        assert mo["activation_cost_eur"] < pr["activation_cost_eur"]
        assert mo["shortfall_energy_kwh"] <= pr["shortfall_energy_kwh"] + _scale_tol(
            req_e
        )
        assert mo["net_profit_eur"] > pr["net_profit_eur"]

        expected_profit = math.fsum(
            [
                mo["capacity_revenue_eur"],
                mo["activation_revenue_eur"],
                -mo["activation_cost_eur"],
                -mo["non_delivery_penalty_eur"],
            ]
        )
        assert mo["net_profit_eur"] == pytest.approx(
            expected_profit, abs=_scale_tol(abs(expected_profit))
        )


# ---------------------------------------------------------------------------
# Unified Entry Point
# ---------------------------------------------------------------------------
class TestEvaluateVppPortfolio:
    def test_evaluate_with_and_without_dispatch(self) -> None:
        assets = [
            _make_asset("b1", p_max_kw=300.0, availability_prob=0.98),
            _make_asset(
                "c1",
                asset_type="chp",
                p_max_kw=400.0,
                availability_prob=0.96,
                marginal_activation_cost_eur_per_kwh=0.18,
            ),
        ]
        res_no_dispatch = evaluate_vpp_portfolio({"assets": assets})
        assert res_no_dispatch["dispatch"] is None
        assert res_no_dispatch["firm_capacity"]["total_installed_kw"] == pytest.approx(
            700.0
        )
        assert "fcr" in res_no_dispatch["prequalification"]["products"]

        res_full = evaluate_vpp_portfolio(
            {
                "assets": assets,
                "confidence_level": 0.95,
                "activation_request_kw": [250.0, 500.0, 0.0],
                "step_hours": 0.5,
                "activation_price_eur_per_kwh": 0.25,
                "capacity_price_eur_per_kw_h": 0.02,
                "penalty_eur_per_kwh": 1.0,
            }
        )
        assert res_full["dispatch"] is not None
        assert res_full["dispatch"]["contracted_capacity_kw"] == pytest.approx(
            res_full["firm_capacity"]["firm_capacity_kw"]
        )


# ---------------------------------------------------------------------------
# Strict Validation Edge Cases
# ---------------------------------------------------------------------------
class TestStrictValidation:
    def test_portfolio_and_asset_structure_errors(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            calculate_portfolio_firm_capacity([])
        with pytest.raises(ValueError, match="non-empty sequence"):
            calculate_portfolio_firm_capacity("not-a-list")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="mapping"):
            calculate_portfolio_firm_capacity(["bad"])  # type: ignore[list-item]
        with pytest.raises(ValueError, match="portfolio_input"):
            evaluate_vpp_portfolio("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="assets"):
            evaluate_vpp_portfolio({})

    def test_asset_id_and_type_validation(self) -> None:
        with pytest.raises(ValueError, match="asset_id"):
            calculate_portfolio_firm_capacity([_make_asset("   ")])
        with pytest.raises(ValueError, match="Duplicate asset_id"):
            calculate_portfolio_firm_capacity([_make_asset("dup"), _make_asset("dup")])
        with pytest.raises(ValueError, match="asset_type"):
            calculate_portfolio_firm_capacity(
                [_make_asset("a1", asset_type="nuclear_fusion")]
            )

    @pytest.mark.parametrize(
        "bad_val", [math.nan, math.inf, -math.inf, True, False, "10"]
    )
    def test_rejects_nan_inf_bool_and_non_numeric(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            calculate_portfolio_firm_capacity([_make_asset("a1", p_max_kw=bad_val)])
        with pytest.raises(ValueError):
            calculate_portfolio_firm_capacity(
                [_make_asset("a1")], confidence_level=bad_val
            )

    @pytest.mark.parametrize(
        "field,bad_value",
        [
            ("p_max_kw", -1.0),
            ("availability_prob", 0.0),
            ("availability_prob", -0.1),
            ("availability_prob", 1.0001),
            ("ramp_kw_per_min", -0.5),
            ("response_time_s", -1.0),
            ("max_duration_hours", -0.25),
            ("co2_kg_per_kwh", -0.01),
        ],
    )
    def test_rejects_out_of_range_asset_fields(
        self, field: str, bad_value: float
    ) -> None:
        asset = _make_asset("a1")
        asset[field] = bad_value
        with pytest.raises(ValueError):
            calculate_portfolio_firm_capacity([asset])

    def test_confidence_limit_and_bins_validation(self) -> None:
        assets = [_make_asset("a1")]
        for bad_alpha in (0.0, 1.0, -0.5, 1.5):
            with pytest.raises(ValueError, match="confidence_level"):
                calculate_portfolio_firm_capacity(assets, confidence_level=bad_alpha)
        with pytest.raises(ValueError, match="exact_limit"):
            calculate_portfolio_firm_capacity(assets, exact_limit=-1)
        with pytest.raises(ValueError, match="exact_limit"):
            calculate_portfolio_firm_capacity(assets, exact_limit=True)
        with pytest.raises(ValueError, match="quantization_bins"):
            calculate_portfolio_firm_capacity(assets, quantization_bins=0)

    def test_product_specs_validation(self) -> None:
        assets = [_make_asset("a1")]
        with pytest.raises(ValueError, match="product_specs"):
            screen_entsoe_prequalification(assets, product_specs="bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty strings"):
            screen_entsoe_prequalification(assets, product_specs={"": {}})
        with pytest.raises(ValueError, match="must be a mapping"):
            screen_entsoe_prequalification(assets, product_specs={"fcr": "bad"})  # type: ignore[dict-item]
        with pytest.raises(ValueError, match="missing required key"):
            screen_entsoe_prequalification(
                assets, product_specs={"custom": {"min_bid_kw": 100.0}}
            )
        with pytest.raises(ValueError):
            screen_entsoe_prequalification(
                assets, product_specs={"fcr": {"min_bid_kw": -10.0}}
            )

    def test_dispatch_validation_errors(self) -> None:
        assets = [_make_asset("a1", co2_kg_per_kwh=None)]
        # Non-positive step_hours
        with pytest.raises(ValueError, match="step_hours"):
            dispatch_vpp_activation(assets, [10.0], step_hours=0.0)
        with pytest.raises(ValueError, match="step_hours"):
            dispatch_vpp_activation(assets, [10.0], step_hours=-1.0)
        # Empty / invalid requests
        with pytest.raises(ValueError, match="non-empty"):
            dispatch_vpp_activation(assets, [])
        with pytest.raises(ValueError, match="non-empty sequence"):
            dispatch_vpp_activation(assets, "123")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match=">= 0.0"):
            dispatch_vpp_activation(assets, [-5.0])
        # Invalid flags
        with pytest.raises(ValueError, match="bool"):
            dispatch_vpp_activation(assets, [10.0], enforce_ramp_limits=1)  # type: ignore[arg-type]
        # Availability multipliers errors
        with pytest.raises(ValueError, match="mapping"):
            dispatch_vpp_activation(
                assets,
                [10.0],
                availability_multipliers="bad",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="unknown asset_id"):
            dispatch_vpp_activation(
                assets, [10.0], availability_multipliers={"missing": [1.0]}
            )
        with pytest.raises(ValueError, match="sequence"):
            dispatch_vpp_activation(
                assets,
                [10.0],
                availability_multipliers={"a1": "1"},  # type: ignore[dict-item]
            )
        with pytest.raises(ValueError, match="length"):
            dispatch_vpp_activation(
                assets, [10.0, 20.0], availability_multipliers={"a1": [1.0]}
            )
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            dispatch_vpp_activation(
                assets, [10.0], availability_multipliers={"a1": [1.2]}
            )
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            dispatch_vpp_activation(
                assets, [10.0], availability_multipliers={"a1": [-0.1]}
            )
        # Mismatched price series / invalid scalar
        with pytest.raises(ValueError, match="length"):
            dispatch_vpp_activation(
                assets, [10.0, 20.0], activation_price_eur_per_kwh=[0.1]
            )
        with pytest.raises(ValueError, match="finite number or sequence"):
            dispatch_vpp_activation(
                assets,
                [10.0],
                activation_price_eur_per_kwh="0.1",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match=">= 0.0"):
            dispatch_vpp_activation(assets, [10.0], penalty_eur_per_kwh=-1.0)
        with pytest.raises(ValueError, match=">= 0.0"):
            dispatch_vpp_activation(assets, [10.0], capacity_price_eur_per_kw_h=-0.5)
        with pytest.raises(ValueError, match=">= 0.0"):
            dispatch_vpp_activation(assets, [10.0], contracted_capacity_kw=-10.0)
