"""Unit tests for ancillary_markets_service and Pydantic schema validation."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType
from app.schemas.ancillary_markets import (
    BessStackSpec,
    PortfolioPrequalificationRequest,
    RevenueStackRequest,
    VppAssetInput,
)
from app.services import ancillary_markets_service
from app.services.ancillary_markets_service import AncillaryMarketsError


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset_id",
    [
        "se_bengtsfors_3500kwh_fcr_afrr",
        "nl_commercial_bess_fcr_peak",
        "be_lec_bess_afrr_mfrr",
    ],
)
async def test_revenue_stack_presets_feasible_reconciled_and_positive_uplift(
    preset_id: str,
) -> None:
    """All labelled NL/SE/BE presets must be feasible, reconciled, and beat DA-only."""
    db = MagicMock()
    req = RevenueStackRequest(sample_preset=preset_id)  # type: ignore[arg-type]
    res = await ancillary_markets_service.evaluate_revenue_stack(db, 1, req)

    assert res.data_source == "sample_preset"
    assert res.preset_id == preset_id
    assert res.feasible is True
    assert res.energy_reconciled is True
    assert res.revenue_reconciled is True
    assert res.net_value_eur > 0.0
    assert res.stacking_uplift_eur > 0.0
    assert res.stacking_uplift_pct is not None and res.stacking_uplift_pct > 0.0
    assert len(res.timeseries.p_fcr_kw) == res.n_steps
    assert len(res.timeseries.soc_kwh) == res.n_steps
    assert len(res.timeseries.ler_soc_lower_kwh) == res.n_steps
    assert len(res.timeseries.ler_soc_upper_kwh) == res.n_steps


@pytest.mark.asyncio
async def test_revenue_stack_converts_soc_fractions_to_kwh() -> None:
    """Fraction SoC inputs are explicitly scaled to kWh for ancillary_service_stack."""
    db = MagicMock()
    req = RevenueStackRequest(
        country="NL",
        horizon_steps=24,
        bess=BessStackSpec(
            energy_capacity_kwh=2000.0,
            p_charge_max_kw=800.0,
            p_discharge_max_kw=800.0,
            soc_min_fraction=0.15,
            soc_max_fraction=0.85,
            soc_initial_fraction=0.50,
        ),
    )
    res = await ancillary_markets_service.evaluate_revenue_stack(db, 1, req)

    assert res.data_source == "user_supplied"
    assert res.bess_summary.soc_min_kwh == pytest.approx(300.0)
    assert res.bess_summary.soc_max_kwh == pytest.approx(1700.0)
    assert res.bess_summary.soc_initial_kwh == pytest.approx(1000.0)
    assert res.feasible is True
    assert res.revenue_reconciled is True
    assert res.energy_reconciled is True


def test_revenue_stack_rejects_invalid_fcr_block_alignment() -> None:
    """fcr_block_hours not an integer multiple of dt_hours fails schema validation."""
    with pytest.raises(ValidationError, match="positive integer multiple"):
        RevenueStackRequest(
            dt_hours=1.5,
            fcr_block_hours=4.0,
            enforce_fcr_blocks=True,
        )


def test_revenue_stack_rejects_nan_and_extra_fields() -> None:
    """Non-finite numbers and unexpected keys are rejected at the Pydantic boundary."""
    with pytest.raises(ValidationError):
        RevenueStackRequest(degradation_eur_per_kwh=float("nan"))

    with pytest.raises(ValidationError):
        RevenueStackRequest(degradation_eur_per_kwh=float("inf"))

    with pytest.raises(ValidationError):
        RevenueStackRequest.model_validate({"unexpected_field": 123})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset_id",
    [
        "se_bengtsfors_mixed_vpp",
        "nl_commercial_flex_pool",
        "be_lec_aggregated_ders",
    ],
)
async def test_portfolio_presets_confidence_pooling_and_merit_order_dominance(
    preset_id: str,
) -> None:
    """All portfolio presets satisfy confidence, non-negative pooling gain, and merit-order savings."""
    db = MagicMock()
    req = PortfolioPrequalificationRequest(
        sample_preset=preset_id,  # type: ignore[arg-type]
        confidence_level=0.95,
        run_sample_activation=True,
    )
    res = await ancillary_markets_service.evaluate_portfolio_prequalification(
        db, 1, req
    )

    assert res.data_source == "sample_preset"
    assert res.firm_capacity.achieved_confidence >= 0.95
    assert res.firm_capacity.pooling_gain_kw >= 0.0
    assert res.firm_capacity.n_minus_1_kw <= res.firm_capacity.total_installed_kw
    assert res.firm_capacity.n_minus_2_kw <= res.firm_capacity.n_minus_1_kw
    assert "fcr" in res.prequalification.products
    assert "afrr" in res.prequalification.products
    assert "mfrr" in res.prequalification.products
    assert res.prequalification.products["fcr"].prequalified is True

    assert res.dispatch is not None
    assert res.dispatch.comparison.activation_cost_savings_eur >= -1e-9
    assert (
        res.dispatch.merit_order.activation_cost_eur
        <= res.dispatch.pro_rata.activation_cost_eur + 1e-9
    )
    assert res.dispatch.merit_order.max_conservation_error_kw <= 1e-6


@pytest.mark.asyncio
async def test_db_asset_mapping_converts_uppercase_enums_and_excludes_thermal() -> None:
    """DB AssetType enums map explicitly to lowercase VALID_ASSET_TYPES; boilers are excluded."""
    fake_env = SimpleNamespace(id=42, user_id=7, name="Test District", country="SE")
    fake_assets = [
        SimpleNamespace(
            id=1,
            name="Main BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=500.0,
            storage_kwh=1200.0,
            efficiency=0.92,
        ),
        SimpleNamespace(
            id=2,
            name="Roof PV",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=300.0,
            storage_kwh=None,
            efficiency=None,
        ),
        SimpleNamespace(
            id=3,
            name="EV Depot",
            asset_type=AssetType.EV_CHARGER,
            capacity_kw=200.0,
            storage_kwh=None,
            efficiency=None,
        ),
        SimpleNamespace(
            id=4,
            name="Gas Boiler",
            asset_type=AssetType.BOILER,
            capacity_kw=400.0,
            storage_kwh=None,
            efficiency=0.95,
        ),
    ]

    db = MagicMock()
    with (
        patch.object(
            ancillary_markets_service.environment_repo,
            "get_environment",
            new=AsyncMock(return_value=fake_env),
        ),
        patch.object(
            ancillary_markets_service.asset_repo,
            "get_assets",
            new=AsyncMock(return_value=fake_assets),
        ),
    ):
        res = await ancillary_markets_service.evaluate_portfolio_prequalification(
            db,
            user_id=7,
            request=PortfolioPrequalificationRequest(
                environment_id=42,
                confidence_level=0.90,
                run_sample_activation=True,
            ),
        )

    assert res.data_source == "database_assets_with_entsoe_defaults"
    assert res.environment_name == "Test District"
    assert [a.asset_type for a in res.included_assets] == [
        "bess",
        "pv_curtailable",
        "ev_fleet",
    ]
    assert len(res.excluded_assets) == 1
    assert res.excluded_assets[0].asset_type == "BOILER"
    assert res.firm_capacity.total_installed_kw == pytest.approx(1000.0)


@pytest.mark.asyncio
async def test_foreign_environment_raises_404() -> None:
    """Attempting to hydrate another user's environment raises 404."""
    foreign_env = SimpleNamespace(id=99, user_id=999, name="Other User", country="NL")
    db = MagicMock()
    with patch.object(
        ancillary_markets_service.environment_repo,
        "get_environment",
        new=AsyncMock(return_value=foreign_env),
    ):
        with pytest.raises(AncillaryMarketsError) as exc_info:
            await ancillary_markets_service.evaluate_revenue_stack(
                db, user_id=7, request=RevenueStackRequest(environment_id=99)
            )
    assert exc_info.value.status_code == 404


def test_portfolio_rejects_duplicate_asset_ids_and_invalid_confidence() -> None:
    """Duplicate asset IDs and out-of-range confidence levels fail validation."""
    asset = VppAssetInput(
        asset_id="dup_1",
        asset_type="bess",
        p_max_kw=200.0,
        availability_prob=0.95,
        ramp_kw_per_min=800.0,
        response_time_s=2.0,
        max_duration_hours=2.0,
        marginal_activation_cost_eur_per_kwh=0.06,
    )
    with pytest.raises(ValidationError, match="Duplicate asset_id"):
        PortfolioPrequalificationRequest(assets=[asset, asset])

    with pytest.raises(ValidationError):
        PortfolioPrequalificationRequest(confidence_level=1.0)
