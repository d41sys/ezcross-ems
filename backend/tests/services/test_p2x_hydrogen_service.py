"""Unit tests for P2xHydrogenService and P2X request schemas."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType, Country
from app.schemas.p2x_hydrogen import (
    HydrogenRefuelingStationRequest,
    HydrogenValueChainRequest,
    PowerToGasBlendingRequest,
)
from app.services.p2x_hydrogen_service import (
    EnvironmentNotFoundError,
    P2xHydrogenService,
)


@pytest.fixture(autouse=True)
async def clean_db() -> None:  # type: ignore[override]
    """No-op override: service unit tests mock repositories and need no DB."""


def _sample_value_chain_request(
    **overrides: object,
) -> HydrogenValueChainRequest:
    base: dict[str, object] = {
        "available_power_kw": [
            400.0,
            600.0,
            900.0,
            1200.0,
            1600.0,
            1900.0,
            2000.0,
            1800.0,
            1500.0,
            1100.0,
            800.0,
            500.0,
        ],
        "rated_capacity_kw": 2000.0,
        "technology": "PEM",
        "timestep_hours": 1.0,
        "storage_capacity_kg": 1000.0,
        "initial_storage_kg": 250.0,
        "storage_pressure_bar": 350.0,
        "electricity_price_eur_per_kwh": 0.045,
        "h2_demand_kg": [15.0] * 12,
    }
    base.update(overrides)
    return HydrogenValueChainRequest.model_validate(base)


def _sample_gas_blending_request(
    **overrides: object,
) -> PowerToGasBlendingRequest:
    base: dict[str, object] = {
        "elec_price_eur_per_kwh": [
            -0.02,
            0.01,
            0.015,
            0.02,
            0.08,
            0.12,
            0.11,
            0.07,
            0.03,
            0.01,
            -0.01,
            0.04,
        ],
        "gas_demand_kw_th": [1200.0] * 12,
        "gas_price_eur_per_kwh_th": 0.06,
        "curtailed_res_kw": [
            900.0,
            700.0,
            500.0,
            400.0,
            0.0,
            0.0,
            0.0,
            0.0,
            300.0,
            600.0,
            900.0,
            200.0,
        ],
    }
    base.update(overrides)
    return PowerToGasBlendingRequest.model_validate(base)


def _sample_hrs_request(
    **overrides: object,
) -> HydrogenRefuelingStationRequest:
    base: dict[str, object] = {
        "h35_demand_kg": [20.0, 25.0, 30.0, 35.0, 25.0, 20.0, 30.0, 40.0],
        "h70_demand_kg": [15.0, 20.0, 30.0, 35.0, 30.0, 20.0, 25.0, 30.0],
        "electricity_price_eur_per_kwh": [
            0.02,
            0.02,
            0.09,
            0.14,
            0.15,
            0.10,
            0.03,
            0.02,
        ],
        "pv_generation_kw": [0.0, 200.0, 800.0, 1200.0, 1000.0, 400.0, 0.0, 0.0],
        "electrolyser_max_power_kw": 3000.0,
        "storage_terminal_min_kg": 620.0,
    }
    base.update(overrides)
    return HydrogenRefuelingStationRequest.model_validate(base)


def test_schemas_enforce_strict_validation_and_bounds() -> None:
    # Extra field rejected
    with pytest.raises(ValidationError):
        _sample_value_chain_request(unexpected_field=123)

    # Non-finite float rejected
    with pytest.raises(ValidationError):
        _sample_gas_blending_request(
            elec_price_eur_per_kwh=[float("nan"), 0.02, 0.03, 0.04],
            gas_demand_kw_th=[100.0] * 4,
            curtailed_res_kw=None,
        )

    # All-zero available_power_kw rejected
    with pytest.raises(ValidationError):
        _sample_value_chain_request(
            available_power_kw=[0.0] * 6,
            h2_demand_kg=[5.0] * 6,
        )

    # Invalid grid_spec rejected (NL G-gas must be L_gas)
    with pytest.raises(ValidationError):
        _sample_gas_blending_request(grid_spec="nl_g_gas")

    # Series length mismatch rejected
    with pytest.raises(ValidationError):
        _sample_hrs_request(h70_demand_kg=[10.0, 10.0, 10.0, 10.0])

    # Zero total HRS demand rejected
    with pytest.raises(ValidationError):
        _sample_hrs_request(
            h35_demand_kg=[0.0] * 8,
            h70_demand_kg=[0.0] * 8,
        )


def test_gas_blending_schema_uses_positive_p2g_defaults() -> None:
    req = _sample_gas_blending_request()
    assert req.p_elec_max_kw == 1500.0
    assert req.p_sabatier_h2_max_kw == 800.0
    assert req.pipe_geometric_volume_m3 == 120.0


@pytest.mark.asyncio
async def test_evaluate_value_chain_emits_baseline_delta_and_reconciles() -> None:
    service = P2xHydrogenService(db=MagicMock())
    req = _sample_value_chain_request()

    res = await service.evaluate_value_chain(req, user_id=7)

    assert res.all_reconciled is True
    assert res.summary["rfnbo_compliant"] is True
    assert res.summary["h2_produced_kg"] > 0.0
    assert res.hydrated_from_environment is None

    delta = res.baseline_delta
    assert delta.baseline_label == "Unconstrained grid-powered electrolysis"
    assert delta.baseline_rfnbo_compliant is False
    assert delta.baseline_rfnbo_share == 0.0
    assert delta.ghg_intensity_delta_kg_co2e_per_kg_h2 < 0.0
    assert delta.rfnbo_share_delta > 0.0
    assert delta.baseline_electricity_price_eur_per_kwh == 0.085
    assert delta.lcoh_delta_eur_per_kg == pytest.approx(
        res.summary["net_lcoh_eur_per_kg"] - delta.baseline_net_lcoh_eur_per_kg
    )


@pytest.mark.asyncio
async def test_evaluate_gas_blending_produces_p2g_savings_and_complies() -> None:
    service = P2xHydrogenService(db=MagicMock())
    req = _sample_gas_blending_request()

    res = await service.evaluate_gas_blending(req, user_id=7)

    assert res.metadata["grid_spec"] == "L_gas"
    assert res.kpis["all_constraints_compliant"] is True
    assert res.kpis["total_p2g_gas_kwh_th"] > 0.0
    assert res.kpis["net_savings_eur"] > 0.0
    assert res.kpis["total_curtailed_res_used_kwh"] > 0.0
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_evaluate_hrs_actively_produces_h2_with_terminal_storage_floor() -> None:
    service = P2xHydrogenService(db=MagicMock())
    req = _sample_hrs_request()

    res = await service.evaluate_refueling_station(req, user_id=7)

    assert res.dispatch["summary"]["total_h2_produced_kg"] > 0.0
    assert res.cascade["summary"]["total_dispensed_kg"] > 0.0
    assert res.baseline_delta["cost_savings_eur"] > 0.0
    assert res.baseline_delta["pv_self_consumption_rate"] > 0.0
    assert res.compliance["afir_compliant"] is True
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_environment_hydration_applies_country_defaults_unless_overridden() -> (
    None
):
    fake_env = SimpleNamespace(
        id=42,
        name="Chalmers Green Hub",
        country=Country.SE,
        user_id=7,
    )
    fake_assets = [
        SimpleNamespace(asset_type=AssetType.SOLAR_PV, capacity_kw=350.0),
        SimpleNamespace(asset_type=AssetType.SOLAR_PV, capacity_kw=150.0),
        SimpleNamespace(asset_type=AssetType.BATTERY, capacity_kw=200.0),
    ]
    service = P2xHydrogenService(db=MagicMock())

    with (
        patch(
            "app.services.p2x_hydrogen_service.get_environment",
            new=AsyncMock(return_value=fake_env),
        ),
        patch(
            "app.services.p2x_hydrogen_service.get_assets",
            new=AsyncMock(return_value=fake_assets),
        ),
    ):
        # 1. Value chain hydrates SE grid EF (0.04) when unset
        vc_res = await service.evaluate_value_chain(
            _sample_value_chain_request(environment_id=42), user_id=7
        )
        assert vc_res.hydrated_from_environment is not None
        assert vc_res.hydrated_from_environment.country == "SE"
        assert vc_res.hydrated_from_environment.solar_pv_capacity_kw == 500.0
        assert (
            "grid_ef_kg_co2e_per_kwh"
            in vc_res.hydrated_from_environment.applied_defaults
        )
        # Baseline uses SE grid EF 0.04 -> much lower GHG than NL 0.28
        assert vc_res.baseline_delta.baseline_ghg_intensity_kg_co2e_per_kg_h2 < 3.0

        # 2. Gas blending hydrates H_gas for SE when grid_spec is None
        gb_res = await service.evaluate_gas_blending(
            _sample_gas_blending_request(environment_id=42), user_id=7
        )
        assert gb_res.metadata["grid_spec"] == "H_gas"
        assert gb_res.hydrated_from_environment is not None
        assert "grid_spec" in gb_res.hydrated_from_environment.applied_defaults

        # 3. Explicit grid_spec overrides hydrated country default
        gb_override = await service.evaluate_gas_blending(
            _sample_gas_blending_request(environment_id=42, grid_spec="L_gas"),
            user_id=7,
        )
        assert gb_override.metadata["grid_spec"] == "L_gas"
        assert gb_override.hydrated_from_environment is not None
        assert gb_override.hydrated_from_environment.applied_defaults == []

        # 4. HRS hydrates SE grid EF (0.04) when unset
        hrs_res = await service.evaluate_refueling_station(
            _sample_hrs_request(environment_id=42), user_id=7
        )
        assert hrs_res.hydrated_from_environment is not None
        assert (
            "grid_emission_factor_kg_co2e_per_kwh"
            in hrs_res.hydrated_from_environment.applied_defaults
        )


@pytest.mark.asyncio
async def test_environment_hydration_rejects_unowned_or_missing_environment() -> None:
    service = P2xHydrogenService(db=MagicMock())
    other_env = SimpleNamespace(
        id=99, name="Other User Site", country=Country.NL, user_id=999
    )

    with patch(
        "app.services.p2x_hydrogen_service.get_environment",
        new=AsyncMock(return_value=other_env),
    ):
        with pytest.raises(EnvironmentNotFoundError):
            await service.evaluate_value_chain(
                _sample_value_chain_request(environment_id=99), user_id=7
            )

    with patch(
        "app.services.p2x_hydrogen_service.get_environment",
        new=AsyncMock(return_value=None),
    ):
        with pytest.raises(EnvironmentNotFoundError):
            await service.evaluate_gas_blending(
                _sample_gas_blending_request(environment_id=12345), user_id=7
            )
