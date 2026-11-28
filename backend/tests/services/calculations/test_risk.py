"""Tests for risk scoring calculation functions (Phase 9.2)."""

import pytest

from app.services.calculations.risk import calc_risk_score, scenario_risk_profile


class TestCalcRiskScore:
    def test_returns_expected_keys(self) -> None:
        result = calc_risk_score(0.5, 0.9, 0.3, 0.2)
        assert "market_volatility" in result
        assert "asset_availability" in result
        assert "weather_uncertainty" in result
        assert "regulatory_risk" in result
        assert "aggregate" in result
        assert "risk_level" in result

    def test_all_zero_is_low_risk(self) -> None:
        result = calc_risk_score(0.0, 1.0, 0.0, 0.0)
        assert result["aggregate"] == pytest.approx(0.0)
        assert result["risk_level"] == "low"

    def test_all_high_is_critical(self) -> None:
        result = calc_risk_score(1.0, 0.0, 1.0, 1.0)
        assert result["risk_level"] == "critical"

    def test_medium_risk(self) -> None:
        # market=0.4*4=1.6, avail=(1-0.7)*4=1.2, weather=0.3*4=1.2, reg=0.3*4=1.2
        # aggregate=(1.6+1.2+1.2+1.2)/4=1.3 → medium
        result = calc_risk_score(0.4, 0.7, 0.3, 0.3)
        assert result["risk_level"] == "medium"

    def test_market_volatility_scaling(self) -> None:
        r1 = calc_risk_score(0.25, 1.0, 0.0, 0.0)
        r2 = calc_risk_score(0.75, 1.0, 0.0, 0.0)
        # Higher market_volatility → higher score
        assert r2["market_volatility"] > r1["market_volatility"]

    def test_asset_availability_inverse(self) -> None:
        # High availability (0.95) → low asset risk
        r_good = calc_risk_score(0.0, 0.95, 0.0, 0.0)
        r_bad = calc_risk_score(0.0, 0.2, 0.0, 0.0)
        assert r_bad["asset_availability"] > r_good["asset_availability"]


class TestScenarioRiskProfile:
    def test_returns_risk_dict(self) -> None:
        result = scenario_risk_profile("balanced", "day_ahead", "NL")
        assert "aggregate" in result
        assert "risk_level" in result

    def test_conservative_lower_risk_than_aggressive(self) -> None:
        conservative = scenario_risk_profile("conservative", "day_ahead", "NL")
        aggressive = scenario_risk_profile("aggressive", "day_ahead", "NL")
        # Conservative should have lower asset_availability risk
        assert conservative["asset_availability"] <= aggressive["asset_availability"]

    def test_nl_lower_regulatory_than_be(self) -> None:
        nl = scenario_risk_profile("balanced", "day_ahead", "NL")
        be = scenario_risk_profile("balanced", "day_ahead", "BE")
        assert nl["regulatory_risk"] <= be["regulatory_risk"]

    def test_solar_fraction_affects_weather_uncertainty(self) -> None:
        no_solar = scenario_risk_profile(
            "balanced", "day_ahead", "NL", solar_fraction=0.0
        )
        high_solar = scenario_risk_profile(
            "balanced", "day_ahead", "NL", solar_fraction=0.8
        )
        assert high_solar["weather_uncertainty"] > no_solar["weather_uncertainty"]

    def test_known_market_types(self) -> None:
        for market in [
            "fcr",
            "day_ahead",
            "balancing",
            "frequency",
            "demand_management",
        ]:
            result = scenario_risk_profile("balanced", market, "NL")
            assert "aggregate" in result
