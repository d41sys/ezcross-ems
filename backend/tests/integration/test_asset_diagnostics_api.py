"""DB-backed API integration tests for /api/v1/asset-diagnostics/* endpoints."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType, Country, EnvironmentType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User


async def _get_auth_user(db: AsyncSession, auth_client: AsyncClient) -> User:
    email = getattr(auth_client, "_test_user_email")
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one()


async def _create_foreign_environment(db: AsyncSession) -> Environment:
    other = User(
        email=f"other-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-used-in-direct-db-setup",
        name="Other Owner",
    )
    db.add(other)
    await db.flush()
    foreign_env = Environment(
        name="Foreign Energy Park",
        environment_type=EnvironmentType.LEC,
        country=Country.SE,
        user_id=other.id,
    )
    db.add(foreign_env)
    await db.commit()
    await db.refresh(foreign_env)
    return foreign_env


@pytest.mark.asyncio
async def test_second_life_racks_endpoint_with_environment_hydration_and_authz(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)
    env = Environment(
        name="Bengtsfors Pilot Park",
        environment_type=EnvironmentType.LEC,
        country=Country.SE,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()
    db.add(
        Asset(
            name="Retired EV Pack",
            asset_type=AssetType.BATTERY,
            capacity_kw=500.0,
            storage_kwh=1200.0,
            efficiency=0.92,
            environment_id=env.id,
        )
    )
    await db.commit()

    resp = await auth_client.post(
        "/api/v1/asset-diagnostics/second-life-racks",
        json={"preset": "bengtsfors_3500kwh", "environment_id": env.id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_sample_data"] is True
    assert body["environment_hydration"]["environment_id"] == env.id
    assert "battery_storage_kwh" in body["environment_hydration"]["hydrated_fields"]
    assert (
        body["binning"]["binned_usable_capacity_kwh"]
        > body["binning"]["unsorted_usable_capacity_kwh"]
    )
    assert (
        body["rack_sharing"]["total_optimal_ohmic_loss_kwh"]
        <= body["rack_sharing"]["total_naive_ohmic_loss_kwh"] + 1e-9
    )

    foreign_env = await _create_foreign_environment(db)
    forbidden_resp = await auth_client.post(
        "/api/v1/asset-diagnostics/second-life-racks",
        json={"preset": "bengtsfors_3500kwh", "environment_id": foreign_env.id},
    )
    assert forbidden_resp.status_code == 404


@pytest.mark.asyncio
async def test_bess_thermal_endpoint_with_hydration_and_validation(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)
    env = Environment(
        name="NL Container Site",
        environment_type=EnvironmentType.BUILDING,
        country=Country.NL,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()
    db.add(
        Asset(
            name="Container BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=1000.0,
            storage_kwh=2500.0,
            efficiency=0.94,
            environment_id=env.id,
        )
    )
    await db.commit()

    resp = await auth_client.post(
        "/api/v1/asset-diagnostics/bess-thermal",
        json={
            "preset": "summer_peak_lfp",
            "environment_id": env.id,
            "include_setpoint_tradeoff": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["inputs_summary"]["energy_capacity_kwh"] == pytest.approx(2500.0)
    assert (
        body["optimized"]["total_tms_and_deg_cost_eur"]
        <= body["baseline"]["total_tms_and_deg_cost_eur"] + 1e-6
    )
    assert body["setpoint_tradeoff"] is not None
    assert len(body["setpoint_tradeoff"]["setpoints"]) == 5

    # Reject NaN and extra unknown fields via strict Pydantic v2 config
    nan_resp = await auth_client.post(
        "/api/v1/asset-diagnostics/bess-thermal",
        json={"preset": "summer_peak_lfp", "dt_hours": "NaN"},
    )
    assert nan_resp.status_code == 422

    extra_resp = await auth_client.post(
        "/api/v1/asset-diagnostics/bess-thermal",
        json={"preset": "summer_peak_lfp", "unknown_knob": 42},
    )
    assert extra_resp.status_code == 422


@pytest.mark.asyncio
async def test_pv_iec61724_endpoint_hydrates_pv_capacity_and_diagnoses_faults(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)
    env = Environment(
        name="Campus Rooftop PV",
        environment_type=EnvironmentType.BUILDING,
        country=Country.BE,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()
    db.add(
        Asset(
            name="South Roof Array",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=320.0,
            environment_id=env.id,
        )
    )
    await db.commit()

    resp = await auth_client.post(
        "/api/v1/asset-diagnostics/pv-iec61724",
        json={"preset": "inverter_clipping", "environment_id": env.id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["p0_kwp"] == pytest.approx(320.0)
    assert body["reconciliation"]["all_checks_passed"] is True
    assert body["diagnostics"]["primary_diagnosis"] == "inverter_clipping"
    assert body["clipping"]["clipping_loss_kwh"] > 0.0

    foreign_env = await _create_foreign_environment(db)
    foreign_resp = await auth_client.post(
        "/api/v1/asset-diagnostics/pv-iec61724",
        json={"preset": "healthy_clear_sky", "environment_id": foreign_env.id},
    )
    assert foreign_resp.status_code == 404


@pytest.mark.asyncio
async def test_site_validation_endpoint_valid_invalid_and_foreign_404(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    user = await _get_auth_user(db, auth_client)

    # 1. Valid owned environment
    valid_env = Environment(
        name="Healthy District LEC",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=user.id,
    )
    db.add(valid_env)
    await db.flush()
    db.add(
        LEC(
            name="Substation A",
            transformer_capacity_kw=400.0,
            environment_id=valid_env.id,
        )
    )
    db.add(
        Building(
            name="Civic Hall",
            building_type=BuildingType.OFFICE,
            floor_area_m2=1200.0,
            heating_demand_kwh_m2_yr=65.0,
            electricity_demand_kwh_m2_yr=45.0,
            environment_id=valid_env.id,
        )
    )
    db.add_all(
        [
            Asset(
                name="Rooftop PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=120.0,
                efficiency=0.96,
                environment_id=valid_env.id,
            ),
            Asset(
                name="Community BESS",
                asset_type=AssetType.BATTERY,
                capacity_kw=100.0,
                storage_kwh=250.0,
                efficiency=0.92,
                metadata_={"min_soc": 0.1, "max_soc": 0.9, "initial_soc": 0.5},
                environment_id=valid_env.id,
            ),
            Asset(
                name="Central Heat Pump",
                asset_type=AssetType.HEAT_PUMP,
                capacity_kw=80.0,
                efficiency=3.4,
                environment_id=valid_env.id,
            ),
        ]
    )

    # 2. Misconfigured owned environment (missing heat supply + broken battery capacity/SoC)
    broken_env = Environment(
        name="Uncommissioned Site",
        environment_type=EnvironmentType.BUILDING,
        country=Country.SE,
        user_id=user.id,
    )
    db.add(broken_env)
    await db.flush()
    db.add(
        Building(
            name="Cold Warehouse",
            building_type=BuildingType.WAREHOUSE,
            floor_area_m2=800.0,
            heating_demand_kwh_m2_yr=90.0,
            environment_id=broken_env.id,
        )
    )
    db.add(
        Asset(
            name="Broken BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=50.0,
            storage_kwh=None,
            efficiency=0.9,
            metadata_={"min_soc": 0.85, "max_soc": 0.25},
            environment_id=broken_env.id,
        )
    )
    await db.commit()

    valid_resp = await auth_client.get(
        f"/api/v1/asset-diagnostics/site-validation/{valid_env.id}"
    )
    assert valid_resp.status_code == 200, valid_resp.text
    valid_body = valid_resp.json()
    assert valid_body["valid"] is True
    assert valid_body["error_count"] == 0
    assert valid_body["grid_export_limit_kw"] == pytest.approx(400.0)

    broken_resp = await auth_client.get(
        f"/api/v1/asset-diagnostics/site-validation/{broken_env.id}"
    )
    assert broken_resp.status_code == 200, broken_resp.text
    broken_body = broken_resp.json()
    assert broken_body["valid"] is False
    codes = {issue["code"] for issue in broken_body["issues"]}
    assert "INVALID_CAPACITY" in codes
    assert "CONFLICTING_SOC_BOUNDS" in codes
    assert "MISSING_HEAT_SUPPLY" in codes

    # 3. Foreign user's environment -> 404
    foreign_env = await _create_foreign_environment(db)
    foreign_resp = await auth_client.get(
        f"/api/v1/asset-diagnostics/site-validation/{foreign_env.id}"
    )
    assert foreign_resp.status_code == 404

    # 4. Missing environment -> 404
    missing_resp = await auth_client.get(
        "/api/v1/asset-diagnostics/site-validation/999999"
    )
    assert missing_resp.status_code == 404

    # 5. Unauthenticated request -> 401
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as unauth:
        unauth_resp = await unauth.get(
            f"/api/v1/asset-diagnostics/site-validation/{valid_env.id}"
        )
        assert unauth_resp.status_code == 401
