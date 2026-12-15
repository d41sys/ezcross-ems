"""Pure unit tests for P6 Flexibility Region & P7 Market Flex Offers service."""

from __future__ import annotations

import pytest

from app.models.enums import AssetType, Country
from app.services.flexibility_service import (
    AssetRecord,
    EnvironmentContext,
    compute_environment_flexibility_region,
    generate_environment_market_offers,
    list_market_products,
    translate_asset_to_envelope_input,
    translate_asset_to_market_input,
)


def _sample_env(country: Country = Country.NL) -> EnvironmentContext:
    return EnvironmentContext(
        id=42,
        name="TU/e Campus Microgrid",
        country=country,
        building_count=3,
        weather_data={"hourly_temperatures": [8.0 + (h % 6) for h in range(24)]},
    )


def _sample_portfolio() -> list[AssetRecord]:
    return [
        AssetRecord(
            id=1,
            name="Main BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=500.0,
            storage_kwh=1000.0,
            efficiency=0.92,
            building_id=10,
        ),
        AssetRecord(
            id=2,
            name="Rooftop Solar PV",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=300.0,
            building_id=10,
        ),
        AssetRecord(
            id=3,
            name="Campus EV Hub",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=150.0,
            storage_kwh=600.0,
            building_id=11,
            metadata={"v2g_enabled": True},
        ),
        AssetRecord(
            id=4,
            name="District Heat Pump",
            asset_type=AssetType.HEAT_PUMP,
            capacity_kw=120.0,
            storage_kwh=300.0,
            building_id=12,
        ),
    ]


def test_asset_translation_maps_supported_der_types_and_skips_passive_solar_thermal() -> (
    None
):
    bess = AssetRecord(
        id=1,
        name="BESS",
        asset_type=AssetType.BATTERY,
        capacity_kw=250.0,
        storage_kwh=500.0,
        efficiency=0.90,
    )
    pv = AssetRecord(
        id=2,
        name="PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=200.0,
    )
    solar_thermal = AssetRecord(
        id=3,
        name="Roof Thermal Collector",
        asset_type=AssetType.SOLAR_THERMAL,
        capacity_kw=50.0,
    )

    m_bess = translate_asset_to_market_input(bess, horizon_steps=24, dt_hours=1.0)
    assert m_bess is not None
    assert m_bess["asset_type"] == "BESS"
    assert m_bess["capacity_kw"] == 250.0
    assert m_bess["energy_capacity_kwh"] == 500.0

    e_bess = translate_asset_to_envelope_input(
        bess, horizon_steps=24, dt_hours=1.0, outdoor_temp_c=[10.0] * 24
    )
    assert e_bess is not None
    assert e_bess["asset_type"] == "BESS"
    assert e_bess["soc_max_kwh"] == pytest.approx(450.0)

    m_pv = translate_asset_to_market_input(pv, horizon_steps=24, dt_hours=1.0)
    assert m_pv is not None
    assert m_pv["asset_type"] == "SOLAR_PV"
    assert m_pv["available_power_kw"][0] == 0.0  # midnight
    assert m_pv["available_power_kw"][12] > 100.0  # solar noon

    # Passive solar thermal without electrical coupling yields None (no fake flex)
    assert (
        translate_asset_to_market_input(solar_thermal, horizon_steps=24, dt_hours=1.0)
        is None
    )
    assert (
        translate_asset_to_envelope_input(
            solar_thermal,
            horizon_steps=24,
            dt_hours=1.0,
            outdoor_temp_c=[10.0] * 24,
        )
        is None
    )


def test_higher_confidence_level_strictly_tightens_conservative_envelope() -> None:
    env = _sample_env(Country.NL)
    assets = _sample_portfolio()

    r_80 = compute_environment_flexibility_region(
        env=env,
        assets=assets,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.80,
        forecast_sigma_kw=25.0,
    )
    r_90 = compute_environment_flexibility_region(
        env=env,
        assets=assets,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.90,
        forecast_sigma_kw=25.0,
    )
    r_99 = compute_environment_flexibility_region(
        env=env,
        assets=assets,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.99,
        forecast_sigma_kw=25.0,
    )

    assert len(r_80.p_up_kw) == 24
    assert len(r_80.p_down_kw) == 24
    assert len(r_80.e_up_kwh) == 24
    assert len(r_80.e_down_kwh) == 24

    # Pointwise monotonicity: higher confidence -> strictly tighter (smaller) envelope
    for t in range(24):
        assert r_80.p_up_kw[t] >= r_90.p_up_kw[t] >= r_99.p_up_kw[t] >= 0.0
        assert r_80.p_down_kw[t] >= r_90.p_down_kw[t] >= r_99.p_down_kw[t] >= 0.0

    assert r_80.peak_up_kw > r_90.peak_up_kw > r_99.peak_up_kw > 0.0
    assert r_80.peak_down_kw > r_90.peak_down_kw > r_99.peak_down_kw > 0.0
    assert r_80.raw_region["envelope_region"]["inner_subset_of_outer"] is True


def test_grid_limit_clips_flexibility_envelope() -> None:
    env = _sample_env(Country.NL)
    bess = [
        AssetRecord(
            id=1,
            name="Large BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=500.0,
            storage_kwh=2000.0,
        )
    ]

    unconstrained = compute_environment_flexibility_region(
        env=env,
        assets=bess,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.90,
    )
    clipped = compute_environment_flexibility_region(
        env=env,
        assets=bess,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.90,
        grid_limit_kw=200.0,
    )

    assert unconstrained.peak_up_kw > 300.0
    assert clipped.peak_up_kw <= 200.0
    assert clipped.peak_down_kw <= 200.0


def test_zero_asset_environment_returns_honest_empty_region_and_ineligible_offers() -> (
    None
):
    env = _sample_env(Country.NL)
    response = generate_environment_market_offers(
        env=env,
        assets=[],
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.90,
    )

    assert response.flexibility_region.asset_count == 0
    assert response.flexibility_region.peak_up_kw == 0.0
    assert response.flexibility_region.peak_down_kw == 0.0
    assert response.flexibility_region.total_up_energy_kwh == 0.0
    assert response.flexibility_region.total_down_energy_kwh == 0.0
    assert all(p == 0.0 for p in response.flexibility_region.p_up_kw)
    assert all(p == 0.0 for p in response.flexibility_region.p_down_kw)

    assert response.eligible_product_count == 0
    assert response.total_estimated_revenue_eur == 0.0
    assert response.recommended_stack == []
    assert len(response.offers) == 6
    for offer in response.offers:
        assert offer.eligible is False
        assert offer.offered_up_kw == 0.0
        assert offer.offered_down_kw == 0.0
        assert offer.estimated_revenue_eur == 0.0
        assert (
            "No flexible assets configured in environment"
            in offer.ineligibility_reasons
        )


def test_market_product_eligibility_and_non_overlapping_stack_nl() -> None:
    env = _sample_env(Country.NL)
    # 500 kW BESS + 300 kW PV + 150 kW EV + 120 kW HP -> qualifies for DA, ID, FCR, GOPACS
    # but below 1 MW TenneT aFRR/mFRR minimum bid threshold
    res = generate_environment_market_offers(
        env=env,
        assets=_sample_portfolio(),
        horizon_steps=96,
        dt_hours=0.25,
        confidence_level=0.90,
    )

    by_code = {offer.product_code: offer for offer in res.offers}
    assert set(by_code) == {"DA", "ID", "FCR", "aFRR", "mFRR", "GOPACS"}

    assert by_code["DA"].eligible is True
    assert by_code["ID"].eligible is True
    assert by_code["FCR"].eligible is True
    assert by_code["FCR"].offered_up_kw == by_code["FCR"].offered_down_kw
    assert by_code["GOPACS"].eligible is True
    assert by_code["aFRR"].eligible is False
    assert by_code["aFRR"].ineligibility_reasons
    assert by_code["mFRR"].eligible is False

    assert res.eligible_product_count == 4
    assert res.total_estimated_revenue_eur > 0.0
    assert len(res.recommended_stack) >= 1

    # Non-overlapping stack must never exceed conservative portfolio peak headroom
    total_stack_up = sum(item.allocated_up_kw for item in res.recommended_stack)
    total_stack_down = sum(item.allocated_down_kw for item in res.recommended_stack)
    assert total_stack_up <= res.flexibility_region.peak_up_kw + 1e-4
    assert total_stack_down <= res.flexibility_region.peak_down_kw + 1e-4


def test_slow_chp_only_fails_fast_fcr_response_time_requirement() -> None:
    env = _sample_env(Country.NL)
    chp_only = [
        AssetRecord(
            id=9,
            name="Campus CHP",
            asset_type=AssetType.CHP,
            capacity_kw=500.0,
        )
    ]

    res = generate_environment_market_offers(
        env=env,
        assets=chp_only,
        horizon_steps=24,
        dt_hours=1.0,
        confidence_level=0.90,
        products=["FCR", "DA", "GOPACS"],
    )

    by_code = {o.product_code: o for o in res.offers}
    assert by_code["FCR"].eligible is False
    assert any(
        "response time" in r.lower() for r in by_code["FCR"].ineligibility_reasons
    )
    assert by_code["DA"].eligible is True


def test_list_market_products_returns_all_supported_countries_and_filter() -> None:
    all_catalog = list_market_products()
    assert set(all_catalog.by_country) == {"NL", "SE", "BE"}
    assert len(all_catalog.products) == 18

    nl_catalog = list_market_products(Country.NL)
    assert nl_catalog.country == Country.NL
    assert list(nl_catalog.by_country.keys()) == ["NL"]
    nl_codes = {p.product_code for p in nl_catalog.products}
    assert nl_codes == {"FCR", "aFRR", "mFRR", "DA", "ID", "GOPACS"}
