"""Tests for sensitivity analysis calculation functions (Phase 9.1)."""

import pytest

from app.services.calculations.sensitivity import sensitivity_analysis


class TestSensitivityAnalysis:
    def test_returns_expected_keys(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        assert "series" in result
        assert "tornado" in result
        assert "base_npv" in result

    def test_series_has_three_parameters(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        series = result["series"]
        assert isinstance(series, dict)
        assert "energy_price" in series
        assert "capex" in series
        assert "discount_rate" in series

    def test_energy_price_series_length(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        series = result["series"]
        assert isinstance(series, dict)
        # 7 variations for energy_price and capex
        assert len(series["energy_price"]) == 7
        assert len(series["capex"]) == 7
        # 5 deltas for discount_rate
        assert len(series["discount_rate"]) == 5

    def test_base_npv_at_zero_variation(self) -> None:
        """At 0% variation, each series entry should match base_npv."""
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        base_npv = result["base_npv"]
        series = result["series"]
        assert isinstance(series, dict)

        for param in ["energy_price", "capex"]:
            zero_entry = next(s for s in series[param] if abs(s["variation_pct"]) < 0.1)
            assert zero_entry["npv_eur"] == pytest.approx(base_npv, abs=1.0)

    def test_tornado_sorted_by_range(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        tornado = result["tornado"]
        assert isinstance(tornado, list)
        ranges = [abs(t["high_npv"] - t["low_npv"]) for t in tornado]
        assert ranges == sorted(ranges, reverse=True)

    def test_tornado_has_all_parameters(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        tornado = result["tornado"]
        assert isinstance(tornado, list)
        params = {t["parameter"] for t in tornado}
        assert "energy_price" in params
        assert "capex" in params
        assert "discount_rate" in params

    def test_higher_revenue_increases_npv(self) -> None:
        r_low = sensitivity_analysis(100_000, 5_000, 2_000)
        r_high = sensitivity_analysis(100_000, 30_000, 2_000)
        assert r_high["base_npv"] > r_low["base_npv"]

    def test_zero_revenue_gives_negative_base_npv(self) -> None:
        result = sensitivity_analysis(100_000, 0, 5_000)
        assert result["base_npv"] < 0

    def test_energy_price_positive_variation_increases_npv(self) -> None:
        result = sensitivity_analysis(100_000, 20_000, 5_000)
        series = result["series"]
        assert isinstance(series, dict)
        ep = series["energy_price"]
        pos_entry = next(s for s in ep if abs(s["variation_pct"] - 30) < 1)
        neg_entry = next(s for s in ep if abs(s["variation_pct"] + 30) < 1)
        assert pos_entry["npv_eur"] > neg_entry["npv_eur"]
