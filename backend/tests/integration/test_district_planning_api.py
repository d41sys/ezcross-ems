"""Database integration tests for /api/v1/district-planning/* endpoints.

Verifies against real PostgreSQL (``digires_test``):
- Auth requirement (401 without bearer token)
- Strict ownership isolation (404 on foreign or non-existent ``environment_id``)
- Real DB hydration of ``Environment``, ``Building``, ``Asset``, and ``BuildingTimeSeries``
- Refusal to fabricate synthetic profiles (422 when < 2 buildings have uploaded timeseries)
- Exact conservation receipts and explicit baseline deltas on all 3 endpoints
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import (
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ProfileKind,
)
from app.models.environment import Environment
from app.models.user import User
from tests.conftest import TestSession


async def _create_owned_district_fixture(
    db: AsyncSession,
    *,
    owner_email: str,
    with_timeseries: bool = True,
) -> Environment:
    """Create a real LEC environment with buildings, assets, and optional timeseries."""
    user_res = await db.execute(select(User).where(User.email == owner_email))
    owner = user_res.scalar_one()

    env = Environment(
        name="Eindhoven Living Lab District",
        description="Integration test district environment",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=owner.id,
    )
    db.add(env)
    await db.flush()

    b1 = Building(
        name="Residential Block A",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=1_200.0,
        environment_id=env.id,
    )
    b2 = Building(
        name="Campus Office B",
        building_type=BuildingType.OFFICE,
        floor_area_m2=2_000.0,
        environment_id=env.id,
    )
    db.add_all([b1, b2])
    await db.flush()

    assets = [
        Asset(
            name="Community BESS 1",
            asset_type=AssetType.BATTERY,
            capacity_kw=120.0,
            storage_kwh=320.0,
            efficiency=0.94,
            environment_id=env.id,
            building_id=b1.id,
        ),
        Asset(
            name="District CHP Backup",
            asset_type=AssetType.CHP,
            capacity_kw=100.0,
            efficiency=0.88,
            environment_id=env.id,
            building_id=b2.id,
        ),
        Asset(
            name="Rooftop Solar Array",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=150.0,
            efficiency=0.98,
            environment_id=env.id,
            building_id=b1.id,
        ),
    ]
    db.add_all(assets)

    if with_timeseries:
        db.add_all(
            [
                BuildingTimeSeries(
                    building_id=b1.id,
                    kind=ProfileKind.DEMAND,
                    year=2025,
                    cadence_minutes=60,
                    unit="kW",
                    values=[12.0, 10.0, 8.0, 14.0, 18.0, 16.0],
                    row_count=6,
                ),
                BuildingTimeSeries(
                    building_id=b1.id,
                    kind=ProfileKind.PV,
                    year=2025,
                    cadence_minutes=60,
                    unit="kW",
                    values=[0.0, 5.0, 22.0, 30.0, 18.0, 2.0],
                    row_count=6,
                ),
                BuildingTimeSeries(
                    building_id=b2.id,
                    kind=ProfileKind.DEMAND,
                    year=2025,
                    cadence_minutes=60,
                    unit="kW",
                    values=[6.0, 18.0, 26.0, 28.0, 20.0, 8.0],
                    row_count=6,
                ),
                BuildingTimeSeries(
                    building_id=b2.id,
                    kind=ProfileKind.PV,
                    year=2025,
                    cadence_minutes=60,
                    unit="kW",
                    values=[0.0, 2.0, 6.0, 8.0, 4.0, 0.0],
                    row_count=6,
                ),
            ]
        )

    await db.commit()
    await db.refresh(env)
    return env


async def _register_second_user_headers() -> dict[str, str]:
    async def override_get_db():  # type: ignore[no-untyped-def]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        resp = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-district-{uid}@example.com",
                "password": "otherpassword123",
                "name": "Other Tenant",
            },
        )
        assert resp.status_code == 201
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}


class TestDistrictPlanningApi:
    @pytest.mark.asyncio
    async def test_unauthenticated_requests_rejected_401(
        self, client: AsyncClient
    ) -> None:
        r1 = await client.post(
            "/api/v1/district-planning/project-finance",
            json={
                "capex_eur": 100000,
                "annual_opex_eur": 5000,
                "lifetime_years": 10,
                "discount_rate": 0.05,
                "energy_savings_eur": 20000,
            },
        )
        assert r1.status_code == 401

        r2 = await client.post(
            "/api/v1/district-planning/microgrid-resilience",
            json={"outage": {"critical_load_kw": [10.0]}},
        )
        assert r2.status_code == 401

        r3 = await client.post(
            "/api/v1/district-planning/lec-energy-sharing",
            json={
                "retail_import_eur_per_kwh": 0.3,
                "feed_in_eur_per_kwh": 0.08,
            },
        )
        assert r3.status_code == 401

    @pytest.mark.asyncio
    async def test_project_finance_endpoint_with_db_environment_and_baseline_delta(
        self, auth_client: AsyncClient, db: AsyncSession
    ) -> None:
        env = await _create_owned_district_fixture(
            db,
            owner_email=auth_client._test_user_email,  # type: ignore[attr-defined]
        )

        resp = await auth_client.post(
            "/api/v1/district-planning/project-finance",
            json={
                "environment_id": env.id,
                "capex_eur": 500_000.0,
                "annual_opex_eur": 14_000.0,
                "lifetime_years": 15,
                "discount_rate": 0.06,
                "energy_savings_eur": 58_000.0,
                "faas_revenue_eur": 22_000.0,
                "degradation_rate": 0.005,
                "escalation_rate": 0.02,
                "debt_ratio": 0.60,
                "interest_rate": 0.045,
                "tenor_years": 10,
                "min_dscr_covenant": 1.20,
                "annual_energy_kwh": 520_000.0,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["data_source"] == "database_environment_with_user_inputs"
        assert data["environment_id"] == env.id
        assert data["environment_context"]["name"] == "Eindhoven Living Lab District"
        assert data["environment_context"]["total_pv_kw"] == 150.0
        assert data["environment_context"]["total_bess_kwh"] == 320.0
        assert data["revenue_streams"]["streams_separated"] is True
        assert data["reconciliation"]["all_checks_passed"] is True
        assert data["baseline_delta"]["npv_delta_eur"] > 0.0
        assert data["baseline_delta"]["o1_payback_target_met"] is True
        assert data["debt"]["bankable"] is True

    @pytest.mark.asyncio
    async def test_microgrid_resilience_hydrates_db_assets_and_computes_voll_delta(
        self, auth_client: AsyncClient, db: AsyncSession
    ) -> None:
        env = await _create_owned_district_fixture(
            db,
            owner_email=auth_client._test_user_email,  # type: ignore[attr-defined]
        )

        resp = await auth_client.post(
            "/api/v1/district-planning/microgrid-resilience",
            json={
                "environment_id": env.id,
                "outage": {
                    "critical_load_kw": [55.0, 60.0, 65.0, 70.0, 60.0, 50.0],
                    "pv_available_kw": [0.0, 15.0, 55.0, 75.0, 40.0, 10.0],
                    "include_timeseries": True,
                },
                "sweep": {
                    "critical_load_kw": [55.0, 60.0, 65.0, 70.0, 60.0, 50.0],
                    "pv_available_kw": [0.0, 15.0, 55.0, 75.0, 40.0, 10.0],
                    "outage_duration_hours": 3.0,
                    "stride": 1,
                    "wrap_around": True,
                },
                "voll_eur_per_kwh": 10.0,
                "dt_hours": 1.0,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["verdict"] == "RESILIENT"
        assert data["audit"]["energy_balance_closed"] is True
        assert data["baseline_delta"]["voll_avoided_eur"] > 0.0
        assert data["baseline_delta"]["hours_survived_delta"] == 6.0
        assert len(data["reserve"]["contingencies"]) == 3
        assert any("Hydrated BESS" in note for note in data["hydration_notes"])
        assert any("Hydrated backup CHP" in note for note in data["hydration_notes"])
        assert data["dispatch_trace"] is not None
        assert len(data["dispatch_trace"]["pv_to_load_kw"]) == 6

    @pytest.mark.asyncio
    async def test_lec_energy_sharing_hydrates_db_building_timeseries(
        self, auth_client: AsyncClient, db: AsyncSession
    ) -> None:
        env = await _create_owned_district_fixture(
            db,
            owner_email=auth_client._test_user_email,  # type: ignore[attr-defined]
            with_timeseries=True,
        )

        resp = await auth_client.post(
            "/api/v1/district-planning/lec-energy-sharing",
            json={
                "environment_id": env.id,
                "key_type": "dynamic_proportional",
                "retail_import_eur_per_kwh": 0.30,
                "feed_in_eur_per_kwh": 0.08,
                "local_grid_fee_discount_eur_per_kwh": 0.02,
                "include_shapley": True,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["data_source"] == "database_environment"
        assert data["horizon_steps"] == 6
        assert data["conservation_receipt"]["all_conservation_checks_passed"] is True
        assert data["baseline_delta"]["community_savings_eur"] > 0.0
        assert data["baseline_delta"]["grid_import_reduction_kwh"] > 0.0
        assert len(data["settlement"]["members"]) == 2
        assert data["shapley"]["method"] == "exact"

    @pytest.mark.asyncio
    async def test_lec_energy_sharing_refuses_fabricating_when_timeseries_missing(
        self, auth_client: AsyncClient, db: AsyncSession
    ) -> None:
        env = await _create_owned_district_fixture(
            db,
            owner_email=auth_client._test_user_email,  # type: ignore[attr-defined]
            with_timeseries=False,
        )

        resp = await auth_client.post(
            "/api/v1/district-planning/lec-energy-sharing",
            json={
                "environment_id": env.id,
                "key_type": "dynamic_proportional",
                "retail_import_eur_per_kwh": 0.30,
                "feed_in_eur_per_kwh": 0.08,
            },
        )
        assert resp.status_code == 422
        assert "fewer than 2 buildings" in resp.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_foreign_and_missing_environment_ids_return_404(
        self, auth_client: AsyncClient, db: AsyncSession
    ) -> None:
        env = await _create_owned_district_fixture(
            db,
            owner_email=auth_client._test_user_email,  # type: ignore[attr-defined]
        )
        other_headers = await _register_second_user_headers()

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as other_client:
            r_pf = await other_client.post(
                "/api/v1/district-planning/project-finance",
                headers=other_headers,
                json={
                    "environment_id": env.id,
                    "capex_eur": 100_000.0,
                    "annual_opex_eur": 4_000.0,
                    "lifetime_years": 10,
                    "discount_rate": 0.05,
                    "energy_savings_eur": 20_000.0,
                },
            )
            assert r_pf.status_code == 404

            r_res = await other_client.post(
                "/api/v1/district-planning/microgrid-resilience",
                headers=other_headers,
                json={
                    "environment_id": env.id,
                    "outage": {"critical_load_kw": [20.0, 20.0]},
                },
            )
            assert r_res.status_code == 404

            r_lec = await other_client.post(
                "/api/v1/district-planning/lec-energy-sharing",
                headers=other_headers,
                json={
                    "environment_id": env.id,
                    "retail_import_eur_per_kwh": 0.30,
                    "feed_in_eur_per_kwh": 0.08,
                },
            )
            assert r_lec.status_code == 404

        r_missing = await auth_client.post(
            "/api/v1/district-planning/project-finance",
            json={
                "environment_id": 999_999,
                "capex_eur": 100_000.0,
                "annual_opex_eur": 4_000.0,
                "lifetime_years": 10,
                "discount_rate": 0.05,
                "energy_savings_eur": 20_000.0,
            },
        )
        assert r_missing.status_code == 404
