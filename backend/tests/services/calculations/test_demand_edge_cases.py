"""Edge-case and physical invariant tests for all five demand profile modules."""

from __future__ import annotations

import math
from typing import Any, cast

import pytest

from app.services.calculations.demand_cooling import (
    COOLING_COEFF,
    T_COOLING_THRESHOLD,
    generate_cooling_profile,
)
from app.services.calculations.demand_dhw import (
    _HOURLY_SHAPE as DHW_HOURLY_SHAPE,
)
from app.services.calculations.demand_dhw import (
    DHW_PEAK,
    generate_dhw_profile,
)
from app.services.calculations.demand_electricity import (
    _WEEKDAY_SHAPE,
    _WEEKEND_SHAPE,
    BASE_DEMAND,
    generate_electricity_profile,
)
from app.services.calculations.demand_emobility import (
    _HOURLY_SHAPE as EV_HOURLY_SHAPE,
)
from app.services.calculations.demand_emobility import (
    generate_emobility_profile,
)
from app.services.calculations.demand_heating import (
    SPECIFIC_LOSS,
    T_SET_DEFAULT,
    generate_heating_profile,
)
from app.services.calculations.outdoor_temperature import generate_temperature_profile

ALL_BUILDING_TYPES = tuple(BASE_DEMAND.keys())


class TestCoolingEdgeCases:
    @pytest.mark.parametrize(
        "floor_area",
        [0.0, -100.0, float("nan"), float("inf"), float("-inf")],
    )
    def test_zero_negative_or_non_finite_area_returns_all_zeros(
        self, floor_area: float
    ) -> None:
        temps = [30.0] * 48
        profile = generate_cooling_profile(temps, "OFFICE", floor_area)
        assert profile == [0.0] * 48

    def test_empty_temps_returns_empty_list(self) -> None:
        assert generate_cooling_profile([], "OFFICE", 1000.0) == []

    def test_non_finite_temps_and_threshold_handled_safely(self) -> None:
        temps = [34.0, float("nan"), float("inf"), float("-inf"), 24.0, 20.0]
        profile = generate_cooling_profile(temps, "OFFICE", 1000.0)
        # OFFICE coeff = 1.5 W/m²K -> at 34°C (delta=10K): 1.5 * 1000 * 10 / 1000 = 15.0 kW
        assert profile == [15.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        assert all(math.isfinite(v) and v >= 0.0 for v in profile)

        # Non-finite threshold returns zeros
        assert generate_cooling_profile(
            [30.0, 35.0], "OFFICE", 1000.0, float("nan")
        ) == [
            0.0,
            0.0,
        ]

    def test_case_normalization_and_unknown_building_type_fallback(self) -> None:
        temps = [34.0]
        assert generate_cooling_profile(
            temps, "office", 1000.0
        ) == generate_cooling_profile(temps, "OFFICE", 1000.0)
        # Unknown falls back to 1.2 (same as MIXED)
        assert generate_cooling_profile(
            temps, "UNKNOWN_TYPE", 1000.0
        ) == generate_cooling_profile(temps, "MIXED", 1000.0)

    def test_exact_threshold_boundary_and_extreme_heat(self) -> None:
        temps = [T_COOLING_THRESHOLD - 0.1, T_COOLING_THRESHOLD, 50.0]
        profile = generate_cooling_profile(temps, "RETAIL", 1000.0)
        assert profile[0] == 0.0
        assert profile[1] == 0.0
        expected_extreme = round(
            COOLING_COEFF["RETAIL"] * 1000.0 * (50.0 - T_COOLING_THRESHOLD) / 1000.0, 3
        )
        assert profile[2] == expected_extreme

    def test_country_climate_ordering_be_warmer_than_nl_and_se(self) -> None:
        nl = sum(
            generate_cooling_profile(
                generate_temperature_profile("NL"), "OFFICE", 1000.0
            )
        )
        se = sum(
            generate_cooling_profile(
                generate_temperature_profile("SE"), "OFFICE", 1000.0
            )
        )
        be = sum(
            generate_cooling_profile(
                generate_temperature_profile("BE"), "OFFICE", 1000.0
            )
        )
        assert be > nl > se
        assert se == 0.0  # SE max is 24.0°C, never exceeds 24.0°C threshold


class TestHeatingEdgeCases:
    @pytest.mark.parametrize(
        "floor_area",
        [0.0, -500.0, float("nan"), float("inf"), float("-inf")],
    )
    def test_zero_negative_or_non_finite_area_returns_all_zeros(
        self, floor_area: float
    ) -> None:
        temps = [0.0] * 48
        profile = generate_heating_profile(temps, "RESIDENTIAL", floor_area)
        assert profile == [0.0] * 48

    def test_empty_temps_returns_empty_list(self) -> None:
        assert generate_heating_profile([], "RESIDENTIAL", 1000.0) == []

    def test_non_finite_temps_and_setpoint_handled_safely(self) -> None:
        temps = [0.0, float("nan"), float("inf"), float("-inf"), T_SET_DEFAULT, 30.0]
        profile = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
        # RESIDENTIAL U=1.5 -> at 0°C (delta=20K): 1.5 * 1000 * 20 / 1000 = 30.0 kW
        assert profile == [30.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        assert all(math.isfinite(v) and v >= 0.0 for v in profile)

        assert generate_heating_profile(
            [0.0, 5.0], "RESIDENTIAL", 1000.0, t_set=float("nan")
        ) == [0.0, 0.0]

    def test_extreme_cold_exact_formula(self) -> None:
        temps = [-40.0]
        profile = generate_heating_profile(temps, "WAREHOUSE", 500.0, t_set=20.0)
        expected = round(SPECIFIC_LOSS["WAREHOUSE"] * 500.0 * 60.0 / 1000.0, 3)
        assert profile == [expected]

    def test_case_normalization_and_config_override(self) -> None:
        temps = [10.0, 15.0]
        assert generate_heating_profile(
            temps, "residential", 1000.0
        ) == generate_heating_profile(temps, "RESIDENTIAL", 1000.0)

        cfg = cast(
            Any,
            {
                "heating": {
                    "specific_loss": {"OFFICE": 3.0},
                    "t_set_default": 22.0,
                }
            },
        )
        profile = generate_heating_profile(temps, "OFFICE", 1000.0, config=cfg)
        # delta_t = [12, 7] * 3.0 = [36.0, 21.0]
        assert profile == [36.0, 21.0]

        # Negative specific_loss override must never produce negative demand
        bad_cfg = cast(Any, {"heating": {"specific_loss": {"OFFICE": -2.0}}})
        assert generate_heating_profile(temps, "OFFICE", 1000.0, config=bad_cfg) == [
            0.0,
            0.0,
        ]

    def test_country_climate_ordering_se_gt_nl_gt_be(self) -> None:
        se = sum(
            generate_heating_profile(
                generate_temperature_profile("SE"), "RESIDENTIAL", 1000.0, country="SE"
            )
        )
        nl = sum(
            generate_heating_profile(
                generate_temperature_profile("NL"), "RESIDENTIAL", 1000.0, country="NL"
            )
        )
        be = sum(
            generate_heating_profile(
                generate_temperature_profile("BE"), "RESIDENTIAL", 1000.0, country="BE"
            )
        )
        assert se > nl > be > 0.0


class TestDHWEdgeCases:
    @pytest.mark.parametrize(
        "floor_area",
        [0.0, -50.0, float("nan"), float("inf"), float("-inf")],
    )
    def test_zero_negative_or_non_finite_area_returns_8760_zeros(
        self, floor_area: float
    ) -> None:
        profile = generate_dhw_profile("RESIDENTIAL", floor_area)
        assert len(profile) == 8760
        assert all(v == 0.0 for v in profile)

    def test_case_normalization_and_unknown_fallback(self) -> None:
        assert generate_dhw_profile("hotel", 500.0) == generate_dhw_profile(
            "HOTEL", 500.0
        )
        assert generate_dhw_profile("UNKNOWN", 500.0) == generate_dhw_profile(
            "MIXED", 500.0
        )

    def test_annual_energy_conservation_and_winter_seasonality(self) -> None:
        area = 1000.0
        profile = generate_dhw_profile("RESIDENTIAL", area)
        assert len(profile) == 8760
        assert all(math.isfinite(v) and v >= 0.0 for v in profile)

        # sum(cos(2*pi*d/365) for d in range(365)) == 0, so seasonal term cancels over 365 days
        peak_kw = DHW_PEAK["RESIDENTIAL"] * area / 1000.0
        expected_annual = 365 * 24 * peak_kw * sum(DHW_HOURLY_SHAPE)
        assert sum(profile) == pytest.approx(expected_annual, rel=1e-3)

        # Winter (Jan) demand > summer (Jul) demand due to +10%/-10% seasonality
        assert sum(profile[0:744]) > sum(profile[4344:5088])


class TestEmobilityEdgeCases:
    @pytest.mark.parametrize(
        ("num_chargers", "charger_kw", "utilization"),
        [
            (0, 22.0, 0.3),
            (-5, 22.0, 0.3),
            (5, 0.0, 0.3),
            (5, -11.0, 0.3),
            (5, 22.0, 0.0),
            (5, 22.0, -0.2),
            (5, float("nan"), 0.3),
            (5, float("inf"), 0.3),
            (5, 22.0, float("nan")),
            (5, 22.0, float("inf")),
        ],
    )
    def test_non_positive_or_non_finite_inputs_return_8760_zeros(
        self,
        num_chargers: int,
        charger_kw: float,
        utilization: float,
    ) -> None:
        profile = generate_emobility_profile(num_chargers, charger_kw, utilization)
        assert len(profile) == 8760
        assert all(v == 0.0 for v in profile)

    def test_annual_energy_conservation_and_daily_periodicity(self) -> None:
        num_chargers, charger_kw, utilization = 4, 11.0, 0.25
        profile = generate_emobility_profile(num_chargers, charger_kw, utilization)
        assert len(profile) == 8760
        assert all(math.isfinite(v) and v >= 0.0 for v in profile)

        day_0 = profile[0:24]
        day_100 = profile[2400:2424]
        assert day_0 == day_100

        peak_kw = num_chargers * charger_kw * utilization
        expected_daily = peak_kw * 24.0 * sum(EV_HOURLY_SHAPE)
        assert sum(day_0) == pytest.approx(expected_daily, rel=1e-3)
        assert sum(profile) == pytest.approx(365 * sum(day_0), abs=1e-6)


class TestElectricityEdgeCases:
    @pytest.mark.parametrize(
        "floor_area",
        [0.0, -250.0, float("nan"), float("inf"), float("-inf")],
    )
    def test_zero_negative_or_non_finite_area_returns_8760_zeros(
        self, floor_area: float
    ) -> None:
        profile = generate_electricity_profile("OFFICE", floor_area)
        assert len(profile) == 8760
        assert all(v == 0.0 for v in profile)

    def test_case_normalization_unknown_fallback_and_config_override(self) -> None:
        assert generate_electricity_profile(
            "office", 500.0
        ) == generate_electricity_profile("OFFICE", 500.0)
        assert generate_electricity_profile(
            "UNKNOWN", 500.0
        ) == generate_electricity_profile("MIXED", 500.0)

        cfg = cast(Any, {"electricity": {"base_demand_w_m2": {"OFFICE": 40.0}}})
        default_sum = sum(generate_electricity_profile("OFFICE", 1000.0))
        override_sum = sum(generate_electricity_profile("OFFICE", 1000.0, config=cfg))
        assert override_sum == pytest.approx(2.0 * default_sum, rel=1e-3)

        bad_cfg = cast(Any, {"electricity": {"base_demand_w_m2": {"OFFICE": -10.0}}})
        assert all(
            v == 0.0
            for v in generate_electricity_profile("OFFICE", 1000.0, config=bad_cfg)
        )

    def test_weekday_higher_than_weekend_and_winter_higher_than_summer(self) -> None:
        profile = generate_electricity_profile("OFFICE", 1000.0)
        # Day 0 (Mon) vs Day 5 (Sat)
        monday_sum = sum(profile[0:24])
        saturday_sum = sum(profile[5 * 24 : 6 * 24])
        assert monday_sum > saturday_sum

        # Analytical ratio check for day 0 vs day 5 (adjusted for slight seasonal diff)
        assert sum(_WEEKDAY_SHAPE) > sum(_WEEKEND_SHAPE)

        # Winter (Jan) vs Summer (Jul): +5% vs -5% lighting seasonality
        jan_avg = sum(profile[0:744]) / 744
        jul_avg = sum(profile[4344:5088]) / 744
        assert jan_avg > jul_avg

    @pytest.mark.parametrize("building_type", ALL_BUILDING_TYPES)
    def test_all_building_types_non_negative_and_finite(
        self, building_type: str
    ) -> None:
        temps = generate_temperature_profile("NL")
        for series in (
            generate_electricity_profile(building_type, 500.0),
            generate_dhw_profile(building_type, 500.0),
            generate_heating_profile(temps, building_type, 500.0),
            generate_cooling_profile(temps, building_type, 500.0),
        ):
            assert len(series) == 8760
            assert all(math.isfinite(v) and v >= 0.0 for v in series)
