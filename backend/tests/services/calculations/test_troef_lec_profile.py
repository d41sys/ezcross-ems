from __future__ import annotations

from app.services.calculations.troef_lec_profile import (
    LECBuildingProfileInput,
    build_lec_profile,
)


def test_build_lec_profile_aggregates_building_pv_and_demand() -> None:
    profile = build_lec_profile(
        [
            LECBuildingProfileInput(
                building_id=10,
                building_name="North",
                demand_kw=[2.0, 3.0, 4.0],
                pv_kw=[0.0, 1.0, 3.0],
            ),
            LECBuildingProfileInput(
                building_id=11,
                building_name="South",
                demand_kw=[1.0, 1.0, 2.0],
                pv_kw=[2.0, 0.0, 0.0],
            ),
        ],
        prices_eur_kwh=[0.10, 0.20, 0.30],
        co2_factor_kg_kwh=[0.4, 0.5, 0.6],
    )

    assert profile.building_ids == [10, 11]
    assert profile.pv_by_bus == [[0.0, 1.0, 3.0], [2.0, 0.0, 0.0]]
    assert profile.demand_by_bus == [[2.0, 3.0, 4.0], [1.0, 1.0, 2.0]]
    assert profile.total_pv == [2.0, 1.0, 3.0]
    assert profile.total_demand == [3.0, 4.0, 6.0]
    assert profile.prices_eur_kwh == [0.10, 0.20, 0.30]
    assert profile.co2_factor_kg_kwh == [0.4, 0.5, 0.6]
    assert profile.delta_t_hours == [1.0, 1.0, 1.0]


def test_build_lec_profile_pads_missing_values_and_defaults_market_series() -> None:
    profile = build_lec_profile(
        [
            LECBuildingProfileInput(
                building_id=1,
                building_name="Short",
                demand_kw=[5.0],
                pv_kw=[],
            )
        ],
        horizon_hours=3,
        default_price_eur_kwh=0.25,
        default_co2_factor_kg_kwh=0.389,
    )

    assert profile.demand_by_bus == [[5.0, 0.0, 0.0]]
    assert profile.pv_by_bus == [[0.0, 0.0, 0.0]]
    assert profile.total_demand == [5.0, 0.0, 0.0]
    assert profile.prices_eur_kwh == [0.25, 0.25, 0.25]
    assert profile.co2_factor_kg_kwh == [0.389, 0.389, 0.389]
