"""Unit tests for clean_energy_compliance_service and Pydantic v2 validation."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType, BuildingType, Country
from app.schemas.clean_energy_compliance import (
    EpbdSriRequest,
    HourlyGooRequest,
    PpaHedgeContractItem,
    PpaHedgeRequest,
)
from app.services import clean_energy_compliance_service as svc
from app.services.clean_energy_compliance_service import (
    ComplianceValidationError,
    EnvironmentNotFoundError,
    kw_to_mw,
    kwh_to_mwh,
    map_country_to_bidding_zone,
)


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """Pure unit tests do not touch the database."""


def _make_mock_db(
    *,
    env: object | None,
    buildings: list[object] | None = None,
    assets: list[object] | None = None,
) -> AsyncMock:
    db = AsyncMock()

    env_res = SimpleNamespace(scalar_one_or_none=lambda: env)
    b_res = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: buildings or [])
    )
    a_res = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: assets or []))
    db.execute = AsyncMock(side_effect=[env_res, b_res, a_res])
    return db


def test_unit_conversion_helpers_divide_by_1000() -> None:
    assert kw_to_mw(2500.0) == pytest.approx(2.5)
    assert kw_to_mw(180.0) == pytest.approx(0.18)
    assert kwh_to_mwh(8000.0) == pytest.approx(8.0)
    assert kwh_to_mwh(3500.0) == pytest.approx(3.5)


def test_country_to_bidding_zone_mapping() -> None:
    assert map_country_to_bidding_zone("NL") == "NL"
    assert map_country_to_bidding_zone("SE") == "SE3"
    assert map_country_to_bidding_zone("BE") == "BE"
    assert map_country_to_bidding_zone("de") == "DE"


@pytest.mark.asyncio
async def test_sri_catalogue_returns_method_a_and_b() -> None:
    cat_a = await svc.get_sri_catalogue("A")
    cat_b = await svc.get_sri_catalogue("B")
    assert cat_a.method == "A"
    assert cat_a.service_count == 27
    assert "H-1a" in cat_a.services
    assert cat_b.method == "B"
    assert cat_b.service_count == 54


@pytest.mark.asyncio
@pytest.mark.parametrize("preset", ["nl_campus", "se_office", "be_industrial"])
async def test_evaluate_epbd_sri_presets_improve_with_retrofits(
    preset: str,
) -> None:
    db = AsyncMock()
    req = EpbdSriRequest(preset=preset)  # type: ignore[arg-type]
    res = await svc.evaluate_epbd_sri(db=db, user_id=1, request=req)

    assert res.preset_used == preset
    assert res.is_sample is True
    assert 0.0 <= res.summary.sri_pct <= 100.0
    assert res.summary.post_retrofit_sri_pct is not None
    assert res.summary.post_retrofit_sri_pct > res.summary.sri_pct
    assert len(res.summary.recommended_retrofit_ids) >= 1
    assert res.epbd_compliance is not None
    # Verify country inherited cleanly into epbd_compliance
    assert res.epbd_compliance["country"] == res.sri["country"]


@pytest.mark.asyncio
async def test_evaluate_epbd_sri_inherits_bacs_and_balancing_from_sri() -> None:
    db = AsyncMock()
    req = EpbdSriRequest(
        sri={
            "method": "A",
            "country": "NL",
            "building_type": "non_residential",
            "service_states": {
                "MC-4": 2,
                "MC-13": 2,
                "MC-30": 1,
                "H-1a": 2,
                "H-1d": 2,
            },
        },
        epbd_compliance={
            "building_category": "existing_non_residential",
            "assessment_year": 2026,
            "useful_floor_area_m2": 3000.0,
            "hvac_rated_output_kw": 350.0,
        },
    )
    res = await svc.evaluate_epbd_sri(db=db, user_id=1, request=req)
    assert res.epbd_compliance is not None
    assert res.epbd_compliance["country"] == "NL"
    assert res.epbd_compliance["bacs"]["has_bacs"] is True
    assert res.epbd_compliance["bacs"]["has_automatic_hydronic_balancing"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset", ["nl_campus_247", "se_nordic_247", "be_industrial_247"]
)
async def test_evaluate_hourly_goo_presets_show_bess_cfe_uplift(preset: str) -> None:
    db = AsyncMock()
    req = HourlyGooRequest(preset=preset, horizon_hours=72)  # type: ignore[arg-type]
    res = await svc.evaluate_hourly_goo(db=db, user_id=1, request=req)

    assert res.preset_used == preset
    assert res.horizon_steps == 72
    assert res.storage_dispatch["enabled"] is True
    baseline_cfe = res.accounting["baseline_hourly_cfe_score"]
    optimized_cfe = res.accounting["optimized_hourly_cfe_score"]
    assert optimized_cfe >= baseline_cfe
    assert res.accounting["cfe_uplift_pp"] >= 0.0
    assert res.timeseries is not None
    assert len(res.timeseries["portfolio_load_mwh"]) == 72


@pytest.mark.asyncio
async def test_evaluate_hourly_goo_hydrates_db_kw_kwh_to_mw_mwh() -> None:
    env = SimpleNamespace(
        id=42,
        name="Bengtsfors Test Park",
        country=Country.SE,
        user_id=7,
    )
    buildings = [
        SimpleNamespace(
            id=1,
            building_type=BuildingType.OFFICE,
            floor_area_m2=10000.0,
        )
    ]
    assets = [
        SimpleNamespace(
            id=10,
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=2500.0,
            storage_kwh=None,
        ),
        SimpleNamespace(
            id=11,
            asset_type=AssetType.BATTERY,
            capacity_kw=1500.0,
            storage_kwh=6000.0,
        ),
    ]
    db = _make_mock_db(env=env, buildings=buildings, assets=assets)

    req = HourlyGooRequest(environment_id=42, horizon_hours=48)
    res = await svc.evaluate_hourly_goo(db=db, user_id=7, request=req)

    assert res.hydration is not None
    assert res.hydration.bidding_zone == "SE3"
    assert res.hydration.solar_pv_kw == pytest.approx(2500.0)
    assert res.hydration.solar_pv_mw == pytest.approx(2.5)
    assert res.hydration.battery_power_kw == pytest.approx(1500.0)
    assert res.hydration.battery_power_mw == pytest.approx(1.5)
    assert res.hydration.battery_energy_kwh == pytest.approx(6000.0)
    assert res.hydration.battery_energy_mwh == pytest.approx(6.0)
    # Initial SoC is 25% of 6.0 MWh = 1.5 MWh (never 1500 kWh!)
    assert res.storage_dispatch["initial_soc_mwh"] == pytest.approx(1.5)
    assert res.storage_dispatch["bidding_zone"] == "SE3"
    # Verify total generation is in MW/MWh scale (< 250 MWh over 48h, not 250,000!)
    assert res.portfolio["total_renewable_generation_mwh"] < 500.0


@pytest.mark.asyncio
async def test_evaluate_hourly_goo_missing_environment_raises_404() -> None:
    db = _make_mock_db(env=None)
    with pytest.raises(EnvironmentNotFoundError) as exc_info:
        await svc.evaluate_hourly_goo(
            db=db,
            user_id=99,
            request=HourlyGooRequest(environment_id=999),
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset",
    ["pap_ppa", "baseload_ppa", "two_way_cfd_collar", "multi_contract_overlay"],
)
async def test_evaluate_ppa_hedge_presets_reconcile_and_reduce_variance(
    preset: str,
) -> None:
    db = AsyncMock()
    req = PpaHedgeRequest(preset=preset, horizon_hours=168)  # type: ignore[arg-type]
    res = await svc.evaluate_ppa_hedge(db=db, user_id=1, request=req)

    assert res.preset_used == preset
    assert res.cashflow_reconciled is True
    assert res.hedged_variance_bucket_eur2 < res.merchant_variance_bucket_eur2
    assert res.variance_reduction_pct is not None
    assert res.variance_reduction_pct > 0.0
    assert res.capture_metrics["negative_price_hours"] > 0.0
    assert res.capture_metrics["max_negative_streak_hours"] >= 6.0


@pytest.mark.asyncio
async def test_evaluate_ppa_hedge_accepts_generation_kw_only() -> None:
    db = AsyncMock()
    gen_kw = [1000.0 if 8 <= (t % 24) <= 17 else 0.0 for t in range(48)]
    prices = [
        -10.0 if (t % 24) in (12, 13) else 80.0 + (t % 24) * 2.0 for t in range(48)
    ]
    req = PpaHedgeRequest(
        generation_kw=gen_kw,
        spot_price_eur_per_mwh=prices,
        hedge_type="ppa",
        contract_type="pay_as_produced",
        strike_eur_per_mwh=70.0,
        hedge_ratio=0.85,
        negative_price_rule="zero_floor",
        bucket_steps=24,
    )
    res = await svc.evaluate_ppa_hedge(db=db, user_id=1, request=req)
    assert res.cashflow_reconciled is True
    assert res.is_sample is False
    # 1000 kW * 10h/day * 2 days = 20 MWh
    assert res.capture_metrics["total_generation_mwh"] == pytest.approx(20.0)


@pytest.mark.asyncio
async def test_evaluate_epbd_sri_invalid_service_id_raises_422() -> None:
    db = AsyncMock()
    req = EpbdSriRequest(
        sri={
            "method": "A",
            "country": "NL",
            "building_type": "non_residential",
            "service_states": {"NON_EXISTENT_SERVICE": 1},
        }
    )
    with pytest.raises(ComplianceValidationError) as exc_info:
        await svc.evaluate_epbd_sri(db=db, user_id=1, request=req)
    assert exc_info.value.status_code == 422


def test_pydantic_rejects_nan_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        EpbdSriRequest(budget_eur_override=math.nan)

    with pytest.raises(ValidationError):
        HourlyGooRequest(unknown_extra_field=123)  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        PpaHedgeRequest(strike_eur_per_mwh=math.inf)


def test_pydantic_rejects_both_generation_mw_and_kw() -> None:
    series = [1.0] * 24
    with pytest.raises(ValidationError, match="never both"):
        PpaHedgeRequest(
            generation_mw=series,
            generation_kw=[1000.0] * 24,
            spot_price_eur_per_mwh=[50.0] * 24,
        )


def test_pydantic_rejects_curtail_on_negative_in_multi_contract_overlay() -> None:
    with pytest.raises(ValidationError, match="curtail_on_negative"):
        PpaHedgeRequest(
            preset="pap_ppa",
            contracts=[
                PpaHedgeContractItem(
                    hedge_type="ppa",
                    contract_type="pay_as_produced",
                    strike_eur_per_mwh=68.0,
                    hedge_ratio=0.5,
                    negative_price_rule="curtail_on_negative",
                ),
                PpaHedgeContractItem(
                    hedge_type="two_way_cfd",
                    strike_eur_per_mwh=70.0,
                    collar_low_eur_per_mwh=60.0,
                    collar_high_eur_per_mwh=80.0,
                ),
            ],
        )


def test_pydantic_rejects_invalid_cfd_collar_order() -> None:
    with pytest.raises(ValidationError, match="collar_low <= strike <= collar_high"):
        PpaHedgeRequest(
            preset="two_way_cfd_collar",
            strike_eur_per_mwh=70.0,
            collar_low_eur_per_mwh=75.0,
            collar_high_eur_per_mwh=85.0,
        )
