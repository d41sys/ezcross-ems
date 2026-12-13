"""Unit tests for the Agrivoltaics, BIPV Smart Glazing, and SWRO Desalination service."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.models.enums import AssetType, Country
from app.schemas.agri_bipv_desalination import (
    AgrivoltaicsRequest,
    BipvSmartGlazingRequest,
    SwroDesalinationRequest,
)
from app.services.agri_bipv_desalination_service import (
    AgriBipvDesalinationNotFoundError,
    run_agrivoltaics_co_optimization,
    run_bipv_smart_glazing,
    run_swro_desalination,
)
from app.services.calculations.bipv_smart_glazing import compute_solar_position


def _build_agrivoltaics_payload(**overrides: Any) -> dict[str, Any]:
    epex: list[float] = []
    ghi: list[float] = []
    for t in range(48):
        h = t % 24
        ghi.append(
            round(880.0 * math.sin(math.pi * (h - 5.5) / 15.0), 1)
            if 6 <= h <= 20
            else 0.0
        )
        if 11 <= h <= 14:
            epex.append(-40.0)
        elif 18 <= h <= 21:
            epex.append(145.0)
        else:
            epex.append(62.0)
    base: dict[str, Any] = {
        "epex_price_eur_per_mwh": epex,
        "ghi_w_m2": ghi,
        "latitude_deg": 51.44,
        "start_day_of_year": 172,
        "dt_hours": 1.0,
        "crop_type": "berries",
        "land_area_ha": 2.5,
        "dc_capacity_kw": 850.0,
        "collector_width_m": 2.4,
        "row_pitch_m": 6.5,
        "hub_height_m": 3.2,
        "max_tilt_deg": 55.0,
        "fixed_tilt_deg": 25.0,
    }
    base.update(overrides)
    return base


def _build_bipv_payload(**overrides: Any) -> dict[str, Any]:
    hours = [float(h) + 0.5 for h in range(24)]
    sp = compute_solar_position(
        {"latitude_deg": 51.44, "day_of_year": 172, "solar_hour": hours}
    )
    zenith = [round(z, 2) for z in sp["solar_zenith_deg"]]
    az = [round(a, 2) for a in sp["solar_azimuth_deg"]]
    dni: list[float] = []
    dhi: list[float] = []
    out_temp: list[float] = []
    occ: list[float] = []
    imp_p: list[float] = []
    exp_p: list[float] = []
    for h in range(24):
        alt = 90.0 - zenith[h]
        if alt > 2.0:
            s = math.sin(math.radians(alt))
            dni.append(round(780.0 * (s**0.45), 1))
            dhi.append(round(115.0 * s + 25.0, 1))
        else:
            dni.append(0.0)
            dhi.append(0.0)
        out_temp.append(
            round(19.0 + 11.5 * math.sin(math.pi * max(0, h - 5) / 18.0), 1)
            if 5 <= h <= 23
            else 18.0
        )
        occ.append(1.0 if 8 <= h <= 18 else 0.0)
        p_imp = 0.34 if 13 <= h <= 20 else 0.18
        imp_p.append(p_imp)
        exp_p.append(round(p_imp * 0.35, 3))
    base: dict[str, Any] = {
        "dni_w_m2": dni,
        "dhi_w_m2": dhi,
        "solar_zenith_deg": zenith,
        "solar_azimuth_deg": az,
        "outdoor_temp_c": out_temp,
        "import_price_eur_per_kwh": imp_p,
        "export_price_eur_per_kwh": exp_p,
        "occupancy": occ,
        "internal_heat_gain_kw": [14.0 if 8 <= h <= 18 else 2.5 for h in range(24)],
        "base_electric_load_kw": [18.0 if 8 <= h <= 18 else 6.0 for h in range(24)],
        "facade_azimuth_deg": 205.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 220.0,
        "bipv_efficiency_stc": 0.175,
        "window_area_m2": 140.0,
        "floor_area_m2": 900.0,
        "q_cool_max_kw": 75.0,
        "q_heat_max_kw": 55.0,
        "enforce_glare_limit": True,
        "glare_penalty_eur_per_klux_h": 0.4,
    }
    base.update(overrides)
    return base


def _build_swro_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "water_demand_m3": [
            220,
            200,
            190,
            195,
            210,
            260,
            340,
            410,
            440,
            430,
            410,
            395,
            385,
            375,
            380,
            400,
            440,
            480,
            510,
            470,
            410,
            350,
            290,
            240,
        ],
        "electricity_price_eur_per_kwh": [
            0.07,
            0.06,
            0.055,
            0.055,
            0.065,
            0.09,
            0.15,
            0.19,
            0.21,
            0.17,
            0.12,
            0.08,
            0.06,
            0.06,
            0.09,
            0.16,
            0.24,
            0.32,
            0.36,
            0.33,
            0.25,
            0.18,
            0.12,
            0.08,
        ],
        "pv_generation_kw": [
            0,
            0,
            0,
            0,
            0,
            30,
            180,
            420,
            720,
            980,
            1180,
            1300,
            1340,
            1280,
            1120,
            860,
            540,
            240,
            60,
            0,
            0,
            0,
            0,
            0,
        ],
        "tank_capacity_m3": 3600.0,
        "fire_reserve_m3": 600.0,
        "initial_tank_volume_m3": 1800.0,
        "terminal_volume_min_m3": 1800.0,
        "terminal_volume_max_m3": 3600.0,
        "membrane_physics": {
            "feed_salinity_g_per_l": 35.0,
            "feed_temperature_c": 22.0,
            "recovery_ratio": 0.45,
            "nominal_permeate_flow_m3_per_h": 650.0,
            "erd_efficiency": 0.96,
            "n_sec_bands": 3,
        },
        "plant_capex_eur": 8500000.0,
        "tank_capex_eur": 950000.0,
        "fixed_om_eur_per_year": 320000.0,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_agrivoltaics_service_positive_savings_and_dominance() -> None:
    req = AgrivoltaicsRequest.model_validate(_build_agrivoltaics_payload())
    res = await run_agrivoltaics_co_optimization(AsyncMock(), 1, req)
    assert res.comparison["strict_dominance_over_baselines"] is True
    assert res.comparison["total_value_gain_vs_pv_only_eur"] > 0.0
    assert res.comparison["total_value_gain_vs_fixed_eur"] > 0.0
    assert res.comparison["negative_price_pv_revenue_saved_eur"] > 0.0
    assert res.hydrated_from_environment is None


@pytest.mark.asyncio
async def test_bipv_service_exclude_none_with_additional_facade_and_parity() -> None:
    req = BipvSmartGlazingRequest.model_validate(
        _build_bipv_payload(
            additional_bipv_facades=[
                {
                    "facade_azimuth_deg": 90.0,
                    "facade_tilt_deg": 90.0,
                    "bipv_area_m2": 80.0,
                }
            ]
        )
    )
    res = await run_bipv_smart_glazing(AsyncMock(), 1, req)
    assert res.kpis["net_electricity_bill_savings_eur"] > 0.0
    assert res.kpis["glare_hours_eliminated"] > 0.0
    assert res.diagnostics["dispatch_economics_parity_error_eur"] < 1e-6
    assert res.diagnostics["max_thermal_balance_error_c"] < 1e-6
    assert res.diagnostics["bipv_energy_balance_error_kwh"] < 1e-6
    assert len(res.bipv["additional_facades"]) == 1


@pytest.mark.asyncio
async def test_swro_service_exclude_none_avoids_key_presence_trap_and_saves_lcow() -> (
    None
):
    req = SwroDesalinationRequest.model_validate(_build_swro_payload())
    res = await run_swro_desalination(AsyncMock(), 1, req)
    assert res.economics["total_cost_savings_eur"] > 0.0
    assert res.economics["lcow_reduction_eur_per_m3"] > 0.0
    assert res.economics["pv_self_consumption_uplift_kwh"] > 0.0
    assert res.dispatch["total_unserved_m3"] == pytest.approx(0.0, abs=1e-6)
    assert res.membrane_physics is not None
    assert res.membrane_physics["brine_compliant"] is True


@pytest.mark.asyncio
async def test_swro_hydration_feasibility_guard_protects_against_undersized_transformer() -> (
    None
):
    fake_env = SimpleNamespace(
        id=42,
        name="Small Coastal Microgrid",
        country=Country.BE,
        latitude=51.2,
        workspace_id=None,
    )
    fake_assets = [SimpleNamespace(asset_type=AssetType.SOLAR_PV, capacity_kw=900.0)]
    fake_lecs = [
        SimpleNamespace(transformer_capacity_kw=250.0)
    ]  # Far below SWRO peak (~1800 kW)

    with (
        patch(
            "app.services.agri_bipv_desalination_service.environment_repo.get_environment",
            new=AsyncMock(return_value=fake_env),
        ),
        patch(
            "app.services.agri_bipv_desalination_service.asset_repo.get_assets",
            new=AsyncMock(return_value=fake_assets),
        ),
        patch(
            "app.services.agri_bipv_desalination_service.building_repo.get_buildings",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.agri_bipv_desalination_service.lec_repo.get_lecs_by_environment",
            new=AsyncMock(return_value=fake_lecs),
        ),
    ):
        req = SwroDesalinationRequest.model_validate(
            _build_swro_payload(environment_id=42)
        )
        res = await run_swro_desalination(AsyncMock(), 7, req)

    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.environment_id == 42
    assert (
        res.hydrated_from_environment.applied_fields[
            "grid_emission_factor_kg_co2_per_kwh"
        ]
        == 0.16
    )
    assert "grid_import_cap_kw" not in res.hydrated_from_environment.applied_fields
    assert any(
        "below estimated SWRO peak demand" in n
        for n in res.hydrated_from_environment.notes
    )
    assert res.dispatch["total_unserved_m3"] == pytest.approx(0.0, abs=1e-6)


@pytest.mark.asyncio
async def test_missing_environment_raises_not_found() -> None:
    with patch(
        "app.services.agri_bipv_desalination_service.environment_repo.get_environment",
        new=AsyncMock(return_value=None),
    ):
        req = AgrivoltaicsRequest.model_validate(
            _build_agrivoltaics_payload(environment_id=99999)
        )
        with pytest.raises(AgriBipvDesalinationNotFoundError):
            await run_agrivoltaics_co_optimization(AsyncMock(), 1, req)


def test_schema_domain_validation_guards() -> None:
    with pytest.raises(ValidationError, match="conflicts with collector_width_m"):
        AgrivoltaicsRequest.model_validate(
            _build_agrivoltaics_payload(row_pitch_m=6.0, gcr=0.6)
        )

    with pytest.raises(ValidationError, match="must exceed ground clearance"):
        AgrivoltaicsRequest.model_validate(
            _build_agrivoltaics_payload(
                collector_width_m=4.0, max_tilt_deg=60.0, hub_height_m=1.2
            )
        )

    with pytest.raises(ValidationError, match="export_price_eur_per_kwh"):
        BipvSmartGlazingRequest.model_validate(
            _build_bipv_payload(export_price_eur_per_kwh=0.99)
        )

    with pytest.raises(ValidationError, match="Specify at most one"):
        SwroDesalinationRequest.model_validate(
            _build_swro_payload(
                retention_per_hour=0.999, evaporation_loss_per_hour=0.001
            )
        )

    with pytest.raises(ValidationError):
        SwroDesalinationRequest.model_validate(
            _build_swro_payload(
                membrane_physics={
                    "recovery_ratio": 0.65,
                    "nominal_permeate_flow_m3_per_h": 500.0,
                }
            )
        )
