"""Service-level tests for C&I demand-response flexibility evaluations and DB hydration."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.models.enums import AssetType, Country, EnvironmentType
from app.repositories import asset as asset_repo
from app.repositories import environment as environment_repo
from app.repositories import lec as lec_repo
from app.repositories import user as user_repo
from app.schemas.ci_flexibility import (
    ChillerConfigInput,
    ChillerTesRequest,
    ColdChainDRRequest,
    DatacenterFlexRequest,
    DatacenterUpsInput,
    DatacenterWorkloadInput,
    IndustrialBatchDRRequest,
    IndustrialBatchJobInput,
    IndustrialDREventInput,
    TesConfigInput,
)
from app.schemas.lec import LECCreate
from app.services import ci_flexibility_service
from app.services.ci_flexibility_service import CIFlexibilityNotFoundError
from tests.conftest import TestSession


def _sample_industrial_request(**overrides: Any) -> IndustrialBatchDRRequest:
    prices_eur_mwh = [
        42.0,
        38.0,
        35.0,
        34.0,
        36.0,
        48.0,
        75.0,
        120.0,
        145.0,
        130.0,
        95.0,
        70.0,
        62.0,
        68.0,
        82.0,
        115.0,
        165.0,
        190.0,
        175.0,
        140.0,
        98.0,
        74.0,
        56.0,
        45.0,
    ]
    base_kw = [40.0] * 24
    defaults: dict[str, Any] = {
        "dt_hours": 1.0,
        "electricity_price_eur_per_mwh": prices_eur_mwh,
        "base_load_kw": base_kw,
        "p_site_max_kw": 250.0,
        "carbon_price_eur_per_tco2": 80.0,
        "peak_tariff_eur_per_kw": 12.0,
        "jobs": [
            IndustrialBatchJobInput(
                job_id="prep_mix",
                duration_steps=2,
                power_kw=55.0,
                release_step=0,
                deadline_step=12,
            ),
            IndustrialBatchJobInput(
                job_id="cure_oven",
                duration_steps=3,
                power_kw=85.0,
                release_step=2,
                deadline_step=20,
                predecessors=["prep_mix"],
            ),
            IndustrialBatchJobInput(
                job_id="pack_line",
                duration_steps=2,
                power_kw=40.0,
                release_step=6,
                deadline_step=24,
                predecessors=["cure_oven"],
                interruptible=True,
                shed_compensation_eur_per_mwh=250.0,
            ),
        ],
        "dr_events": [
            IndustrialDREventInput(
                event_id="gopacs_evening",
                start_step=16,
                end_step=20,
                incentive_eur_per_mwh=180.0,
                target_shed_kw=100.0,
            )
        ],
    }
    defaults.update(overrides)
    return IndustrialBatchDRRequest(**defaults)


def _sample_cold_chain_request(**overrides: Any) -> ColdChainDRRequest:
    ambient_c = [
        14.0,
        13.5,
        13.0,
        12.8,
        13.2,
        14.5,
        16.5,
        19.0,
        21.5,
        24.0,
        26.0,
        27.5,
        28.5,
        29.0,
        28.8,
        28.0,
        26.5,
        24.5,
        22.0,
        20.0,
        18.5,
        17.0,
        15.8,
        14.8,
    ]
    prices_kwh = [
        0.08,
        0.07,
        0.06,
        0.06,
        0.07,
        0.09,
        0.14,
        0.22,
        0.28,
        0.24,
        0.16,
        0.12,
        0.11,
        0.13,
        0.17,
        0.25,
        0.34,
        0.38,
        0.35,
        0.27,
        0.19,
        0.14,
        0.11,
        0.09,
    ]
    defaults: dict[str, Any] = {
        "step_hours": 1.0,
        "t_ambient_c": ambient_c,
        "import_price_eur_per_kwh": prices_kwh,
        "c_air_kwh_per_k": 35.0,
        "c_product_kwh_per_k": 420.0,
        "ua_wall_kw_per_k": 2.4,
        "ua_air_product_kw_per_k": 14.0,
        "q_cool_max_kw": 260.0,
        "t_product_min_c": -22.0,
        "t_product_max_c": -18.0,
        "t_air_min_c": -24.0,
        "t_air_max_c": -17.0,
        "t_setpoint_c": -19.0,
        "refrigerant": "co2_r744",
        "q_infiltration_kw": 12.0,
        "aux_elec_kw": 8.0,
        "peak_demand_charge_eur_per_kw": 8.0,
        "include_timeseries": True,
    }
    defaults.update(overrides)
    return ColdChainDRRequest(**defaults)


def _sample_datacenter_request(**overrides: Any) -> DatacenterFlexRequest:
    base_it = [
        180.0,
        175.0,
        170.0,
        170.0,
        175.0,
        185.0,
        200.0,
        220.0,
        240.0,
        250.0,
        255.0,
        260.0,
        255.0,
        250.0,
        245.0,
        250.0,
        265.0,
        270.0,
        260.0,
        240.0,
        220.0,
        205.0,
        195.0,
        185.0,
    ]
    ambient_c = [
        11.0,
        10.5,
        10.0,
        9.8,
        10.2,
        11.5,
        13.5,
        16.0,
        18.5,
        20.5,
        22.0,
        23.0,
        24.0,
        24.5,
        24.0,
        23.0,
        21.5,
        19.5,
        17.5,
        16.0,
        14.5,
        13.5,
        12.5,
        11.8,
    ]
    prices_kwh = [
        0.07,
        0.06,
        0.06,
        0.06,
        0.07,
        0.09,
        0.13,
        0.19,
        0.24,
        0.21,
        0.15,
        0.12,
        0.11,
        0.12,
        0.15,
        0.22,
        0.31,
        0.35,
        0.32,
        0.25,
        0.18,
        0.13,
        0.10,
        0.08,
    ]
    defaults: dict[str, Any] = {
        "dt_hours": 1.0,
        "base_it_kw": base_it,
        "ambient_temp_c": ambient_c,
        "electricity_price_eur_per_kwh": prices_kwh,
        "cooling_type": "liquid",
        "deferrable_workloads": [
            DatacenterWorkloadInput(
                job_id="ai_train_batch",
                release_step=0,
                deadline_step=20,
                energy_kwh=240.0,
                p_max_kw=60.0,
            ),
            DatacenterWorkloadInput(
                job_id="etl_nightly",
                release_step=6,
                deadline_step=24,
                energy_kwh=120.0,
                p_max_kw=40.0,
            ),
        ],
        "ups": DatacenterUpsInput(
            enabled=True,
            capacity_kwh=400.0,
            p_charge_max_kw=120.0,
            p_discharge_max_kw=120.0,
            autonomy_minutes=10.0,
        ),
        "enable_waste_heat_recovery": True,
        "demand_charge_eur_per_kw": 10.0,
        "heat_price_eur_per_kwh": 0.045,
        "t_dh_supply_c": 65.0,
    }
    defaults.update(overrides)
    return DatacenterFlexRequest(**defaults)


def _sample_chiller_tes_request(**overrides: Any) -> ChillerTesRequest:
    cooling_kw = [
        45.0,
        40.0,
        38.0,
        38.0,
        42.0,
        55.0,
        85.0,
        130.0,
        185.0,
        230.0,
        275.0,
        310.0,
        330.0,
        345.0,
        340.0,
        320.0,
        285.0,
        235.0,
        175.0,
        130.0,
        95.0,
        75.0,
        60.0,
        50.0,
    ]
    ambient_c = [
        15.0,
        14.5,
        14.0,
        13.8,
        14.2,
        15.5,
        17.5,
        20.5,
        23.5,
        26.0,
        28.5,
        30.5,
        32.0,
        32.8,
        32.5,
        31.5,
        29.5,
        27.0,
        24.0,
        21.5,
        19.5,
        18.0,
        16.8,
        15.8,
    ]
    prices_kwh = [
        0.07,
        0.06,
        0.05,
        0.05,
        0.06,
        0.09,
        0.14,
        0.21,
        0.26,
        0.24,
        0.19,
        0.17,
        0.18,
        0.22,
        0.26,
        0.32,
        0.36,
        0.34,
        0.28,
        0.21,
        0.16,
        0.12,
        0.10,
        0.08,
    ]
    defaults: dict[str, Any] = {
        "step_hours": 1.0,
        "cooling_demand_kw_th": cooling_kw,
        "ambient_temp_c": ambient_c,
        "import_price_eur_per_kwh": prices_kwh,
        "chiller": ChillerConfigInput(
            q_max_kw_th=420.0,
            cop_nominal=4.6,
            min_plr=0.2,
            ice_cop_factor=0.74,
            free_cooling_enabled=True,
        ),
        "tes": TesConfigInput(
            storage_type="ice",
            capacity_kwh_th=900.0,
            max_charge_kw_th=220.0,
            max_discharge_kw_th=260.0,
            eta_charge=0.95,
            eta_discharge=0.95,
            standby_gain_per_hour=0.005,
        ),
        "demand_charge_eur_per_kw": 12.0,
    }
    defaults.update(overrides)
    return ChillerTesRequest(**defaults)


async def _create_owned_ci_environment(
    *,
    country: Country = Country.BE,
    transformer_kw: float = 400.0,
    solar_pv_kw: float = 120.0,
    battery_kw: float = 150.0,
    battery_kwh: float = 500.0,
) -> tuple[int, int]:
    async with TestSession() as db:
        unique = uuid.uuid4().hex[:8]
        user = await user_repo.create_user(
            db,
            email=f"ci-svc-{unique}@example.com",
            password_hash="hashed-test-password",
            name="CI Service Tester",
        )
        env = await environment_repo.create_environment(
            db,
            user_id=user.id,
            name=f"CI Industrial Hub {unique}",
            environment_type=EnvironmentType.LEC,
            country=country,
        )
        await lec_repo.create_lec(
            db,
            env.id,
            LECCreate(
                name="Primary MV Transformer",
                transformer_capacity_kw=transformer_kw,
            ),
        )
        await asset_repo.create_asset(
            db,
            env.id,
            name="Rooftop Solar Array",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=solar_pv_kw,
        )
        await asset_repo.create_asset(
            db,
            env.id,
            name="Site BESS / UPS",
            asset_type=AssetType.BATTERY,
            capacity_kw=battery_kw,
            storage_kwh=battery_kwh,
        )
        return user.id, env.id


@pytest.mark.asyncio
async def test_service_industrial_batch_dr_reconciles_and_hydrates() -> None:
    user_id, env_id = await _create_owned_ci_environment(
        country=Country.BE, transformer_kw=350.0
    )
    req = _sample_industrial_request(
        environment_id=env_id,
        p_site_max_kw=None,
        grid_ef_kg_per_kwh=None,
    )
    async with TestSession() as db:
        res = await ci_flexibility_service.run_industrial_batch_dr(db, user_id, req)

    assert res.schedule_feasible is True
    assert res.energy_reconciled is True
    assert res.cost_reconciled is True
    assert res.optimized_total_cost_eur <= res.baseline_total_cost_eur + 1e-6
    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.environment_id == env_id
    assert res.hydrated_from_environment.country == "BE"
    assert res.hydrated_from_environment.transformer_capacity_kw == pytest.approx(350.0)
    assert "p_site_max_kw" in res.hydrated_from_environment.applied_fields
    assert "grid_ef_kg_per_kwh" in res.hydrated_from_environment.applied_fields


@pytest.mark.asyncio
async def test_service_cold_chain_dr_dominance_haccp_and_hydration() -> None:
    user_id, env_id = await _create_owned_ci_environment(
        country=Country.NL, solar_pv_kw=80.0
    )
    req = _sample_cold_chain_request(
        environment_id=env_id,
        pv_kw=None,
        grid_emission_factor_kg_per_kwh=None,
    )
    async with TestSession() as db:
        res = await ci_flexibility_service.run_cold_chain_dr(db, user_id, req)

    assert res.kpis["cost_dominance_verified"] is True
    assert res.kpis["terminal_state_verified"] is True
    assert res.kpis["flexible_haccp_compliance_pct"] == pytest.approx(100.0)
    assert res.flexible["total_cost_eur"] <= res.baseline["total_cost_eur"] + 1e-6
    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.solar_pv_kw == pytest.approx(80.0)
    assert "pv_kw" in res.hydrated_from_environment.applied_fields
    assert (
        "grid_emission_factor_kg_per_kwh"
        in res.hydrated_from_environment.applied_fields
    )


@pytest.mark.asyncio
async def test_service_datacenter_flex_reconciles_and_hydrates_ups_and_pv() -> None:
    user_id, env_id = await _create_owned_ci_environment(
        country=Country.SE, solar_pv_kw=100.0, battery_kw=160.0, battery_kwh=500.0
    )
    req = _sample_datacenter_request(
        environment_id=env_id,
        ups=None,
        renewable_kw=None,
        grid_emission_factor_kg_per_kwh=None,
    )
    async with TestSession() as db:
        res = await ci_flexibility_service.run_datacenter_flex(db, user_id, req)

    assert res.all_reconciled is True
    assert res.flexible["net_cost_eur"] <= res.baseline["net_cost_eur"] + 1e-6
    assert res.waste_heat_revenue_eur > 0.0
    assert res.flexible["ups_enabled"] is True
    assert res.flexible["autonomy_reserve_respected"] is True
    assert res.hydrated_from_environment is not None
    assert res.hydrated_from_environment.country == "SE"
    assert (
        res.hydrated_from_environment.default_emission_factor_kg_per_kwh
        == pytest.approx(0.013)
    )
    assert "ups.capacity_kwh" in res.hydrated_from_environment.applied_fields
    assert "renewable_kw" in res.hydrated_from_environment.applied_fields


@pytest.mark.asyncio
async def test_service_chiller_tes_balanced_dominance_and_hydration() -> None:
    user_id, env_id = await _create_owned_ci_environment(
        country=Country.NL, solar_pv_kw=150.0
    )
    req = _sample_chiller_tes_request(
        environment_id=env_id,
        pv_kw=None,
        emission_factor_kg_per_kwh=None,
    )
    async with TestSession() as db:
        res = await ci_flexibility_service.run_chiller_tes(db, user_id, req)

    assert res.baseline["conservation"]["all_balanced"] is True
    assert res.flexible["conservation"]["all_balanced"] is True
    assert (
        res.flexible["kpis"]["total_cost_eur"]
        <= res.baseline["kpis"]["total_cost_eur"] + 1e-6
    )
    assert res.delta["cost_savings_eur"] >= -1e-6
    assert res.config["rated_eseer"] > 0.0
    assert res.config["rated_iplv"] > 0.0
    assert res.hydrated_from_environment is not None
    assert "pv_kw" in res.hydrated_from_environment.applied_fields
    assert "emission_factor_kg_per_kwh" in res.hydrated_from_environment.applied_fields


@pytest.mark.asyncio
async def test_service_foreign_environment_raises_not_found() -> None:
    _, env_id = await _create_owned_ci_environment()
    async with TestSession() as db:
        other_user = await user_repo.create_user(
            db,
            email=f"other-{uuid.uuid4().hex[:8]}@example.com",
            password_hash="hashed-test-password",
            name="Other User",
        )
        with pytest.raises(CIFlexibilityNotFoundError):
            await ci_flexibility_service.run_industrial_batch_dr(
                db, other_user.id, _sample_industrial_request(environment_id=env_id)
            )
        with pytest.raises(CIFlexibilityNotFoundError):
            await ci_flexibility_service.run_cold_chain_dr(
                db, other_user.id, _sample_cold_chain_request(environment_id=env_id)
            )
        with pytest.raises(CIFlexibilityNotFoundError):
            await ci_flexibility_service.run_datacenter_flex(
                db, other_user.id, _sample_datacenter_request(environment_id=env_id)
            )
        with pytest.raises(CIFlexibilityNotFoundError):
            await ci_flexibility_service.run_chiller_tes(
                db, other_user.id, _sample_chiller_tes_request(environment_id=env_id)
            )
