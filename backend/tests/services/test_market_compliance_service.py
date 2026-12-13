"""Service-layer tests for MarketComplianceService presets and overrides."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.market_compliance import Mtu15MinImpactRequest, NcDrAuditRequest
from app.services.market_compliance_service import MarketComplianceService


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_request_schemas_reject_non_finite_json_tokens(token: str) -> None:
    """Pydantic v2 allow_inf_nan=False rejects NaN/Infinity tokens at schema boundary."""
    with pytest.raises(ValidationError):
        NcDrAuditRequest.model_validate_json(
            f'{{"dr_activation_price_eur_per_mwh": {token}}}'
        )
    with pytest.raises(ValidationError):
        Mtu15MinImpactRequest.model_validate_json(
            f'{{"capacity_tariff_eur_per_kw": {token}}}'
        )


@pytest.mark.asyncio
async def test_nc_dr_presets_contrast_clean_vs_sandbagging_vs_rebound() -> None:
    """Verify the 3 NC DR sample presets yield low / high / moderate risk & exact conservation."""
    service = MarketComplianceService()

    clean = await service.run_nc_dr_audit(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=NcDrAuditRequest(preset="clean_weather_shift_nl"),
    )
    assert clean.is_sample_preset is True
    assert clean.data_source == "sample_preset"
    assert clean.benchmark.all_settlements_conserved is True
    assert clean.benchmark.best_method_id == "weather_regression"
    assert clean.gaming_audit.risk_tier == "low"
    assert clean.gaming_audit.unearned_payout_eur <= 1.0

    sandbag = await service.run_nc_dr_audit(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=NcDrAuditRequest(preset="pre_event_sandbagging_30pct"),
    )
    assert sandbag.benchmark.all_settlements_conserved is True
    assert sandbag.gaming_audit.risk_tier == "high"
    assert sandbag.gaming_audit.unearned_payout_eur > 20.0
    assert "REQUIRE_DMD_SUBMETER" in sandbag.gaming_audit.mitigation_flags

    rebound = await service.run_nc_dr_audit(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=NcDrAuditRequest(preset="high_rebound_ev_depot_se"),
    )
    assert rebound.benchmark.all_settlements_conserved is True
    assert rebound.gaming_audit.risk_tier == "moderate"
    assert rebound.gaming_audit.post_event_rebound_ratio >= 0.30
    assert "MONITOR_POST_EVENT_REBOUND" in rebound.gaming_audit.mitigation_flags


@pytest.mark.asyncio
async def test_mtu_15min_presets_conservation_and_uplift() -> None:
    """Verify all 3 15-min MTU presets conserve energy <= 1e-9 and show clear deltas."""
    service = MarketComplianceService()

    nl = await service.run_mtu_15min_impact(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=Mtu15MinImpactRequest(preset="nl_solar_ramp_negative_prices"),
    )
    assert nl.energy_conserved is True
    assert nl.energy_conservation_error_kwh <= 1e-9
    assert nl.peak_15min_kw >= nl.peak_60min_kw
    assert nl.negative_price_exposure_avoided_eur > 0.0
    assert nl.intra_hour_ramp_capture_kwh > 0.0
    assert nl.brp_imbalance_reduction_pct > 25.0

    be = await service.run_mtu_15min_impact(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=Mtu15MinImpactRequest(preset="be_capacity_peak_15min"),
    )
    assert be.energy_conserved is True
    assert be.peak_visibility_delta_kw > 30.0
    assert be.peak_tariff_delta_eur > 100.0

    se = await service.run_mtu_15min_impact(
        db=None,  # type: ignore[arg-type]
        user_id=1,
        request=Mtu15MinImpactRequest(preset="se_bess_intraday_arbitrage"),
    )
    assert se.energy_conserved is True
    assert se.intra_hour_ramp_capture_kwh > 100.0
    assert se.intra_hour_arbitrage_gain_eur > 0.0
    assert se.energy_cost_delta_eur < 0.0
