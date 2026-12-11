"""Unit and edge-case tests for app.services.calculations.outdoor_temperature."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.outdoor_temperature import (
    COUNTRY_PARAMS,
    generate_temperature_profile,
)


class TestOutdoorTemperatureProfile:
    @pytest.mark.parametrize("country", ["NL", "SE", "BE"])
    def test_exact_length_and_finite_values(self, country: str) -> None:
        temps = generate_temperature_profile(country)
        assert len(temps) == 8760
        assert all(math.isfinite(t) for t in temps)

    @pytest.mark.parametrize(
        ("raw_code", "canonical"),
        [
            ("nl", "NL"),
            ("Nl", "NL"),
            (" nl ", "NL"),
            ("se", "SE"),
            ("Se", "SE"),
            ("  SE\t", "SE"),
            ("be", "BE"),
            ("bE", "BE"),
        ],
    )
    def test_case_and_whitespace_normalization(
        self, raw_code: str, canonical: str
    ) -> None:
        assert generate_temperature_profile(raw_code) == generate_temperature_profile(
            canonical
        )

    @pytest.mark.parametrize("unknown_code", ["XX", "DE", "FR", "", "   "])
    def test_unknown_country_falls_back_to_nl(self, unknown_code: str) -> None:
        assert generate_temperature_profile(
            unknown_code
        ) == generate_temperature_profile("NL")

    def test_determinism_and_config_param_compatibility(self) -> None:
        first = generate_temperature_profile("NL")
        second = generate_temperature_profile("NL", config=None)
        assert first == second

    @pytest.mark.parametrize("country", ["NL", "SE", "BE"])
    def test_annual_mean_and_extrema_match_country_params(self, country: str) -> None:
        t_mean, t_amp_annual, t_amp_daily = COUNTRY_PARAMS[country]
        temps = generate_temperature_profile(country)

        annual_mean = sum(temps) / len(temps)
        assert annual_mean == pytest.approx(t_mean, abs=0.05)

        expected_min = t_mean - t_amp_annual - t_amp_daily
        expected_max = t_mean + t_amp_annual + t_amp_daily
        assert min(temps) == pytest.approx(expected_min, abs=0.05)
        assert max(temps) == pytest.approx(expected_max, abs=0.05)
        assert min(temps) < max(temps)

    def test_annual_mean_ordering_se_lt_nl_lt_be(self) -> None:
        se_mean = sum(generate_temperature_profile("SE")) / 8760
        nl_mean = sum(generate_temperature_profile("NL")) / 8760
        be_mean = sum(generate_temperature_profile("BE")) / 8760
        assert se_mean < nl_mean < be_mean

    @pytest.mark.parametrize("country", ["NL", "SE", "BE"])
    def test_seasonal_winter_minimum_below_summer_maximum(self, country: str) -> None:
        temps = generate_temperature_profile(country)
        jan = temps[0 : 31 * 24]
        jul = temps[181 * 24 : 212 * 24]
        assert min(jan) < max(jul)
        assert sum(jan) / len(jan) < sum(jul) / len(jul)

    @pytest.mark.parametrize("country", ["NL", "SE", "BE"])
    def test_daily_swing_is_plus_minus_four_degrees(self, country: str) -> None:
        _, _, t_amp_daily = COUNTRY_PARAMS[country]
        temps = generate_temperature_profile(country)

        # Inspect a mid-year day (day 100) where all 24 hours share the same annual term
        day_start = 100 * 24
        day_slice = temps[day_start : day_start + 24]
        day_min = min(day_slice)
        day_max = max(day_slice)

        assert (day_max - day_min) == pytest.approx(2.0 * t_amp_daily, abs=0.05)
        # sin(2*pi*h/24 - pi/2) reaches -1 at h=0 and +1 at h=12
        assert day_slice[0] == day_min
        assert day_slice[12] == day_max
