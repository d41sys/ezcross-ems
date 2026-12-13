"""Integration tests for /api/v1/ancillary-markets/* endpoints against digires_test."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.enums import AssetType
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.user import User


async def _create_owned_environment_with_assets(
    db: AsyncSession,
    auth_client: AsyncClient,
) -> Environment:
    user_email = getattr(auth_client, "_test_user_email")
    result = await db.execute(select(User).where(User.email == user_email))
    user = result.scalar_one()

    env = Environment(
        name="Bengtsfors Integration Park",
        environment_type="LEC",
        country="SE",
        latitude=59.03,
        longitude=12.22,
        user_id=user.id,
    )
    db.add(env)
    await db.flush()

    lec = LEC(
        name="Main Substation LEC",
        environment_id=env.id,
        transformer_capacity_kw=2500.0,
    )
    db.add(lec)

    db.add_all(
        [
            Asset(
                name="Primary BESS 2MWh",
                asset_type=AssetType.BATTERY,
                capacity_kw=1000.0,
                storage_kwh=2000.0,
                efficiency=0.90,
                environment_id=env.id,
            ),
            Asset(
                name="Secondary BESS 1MWh",
                asset_type=AssetType.BATTERY,
                capacity_kw=500.0,
                storage_kwh=1000.0,
                efficiency=0.92,
                environment_id=env.id,
            ),
            Asset(
                name="Rooftop Solar Array",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=400.0,
                environment_id=env.id,
            ),
            Asset(
                name="EV Depot Chargers",
                asset_type=AssetType.EV_CHARGER,
                capacity_kw=300.0,
                environment_id=env.id,
            ),
            Asset(
                name="District Heat Pump",
                asset_type=AssetType.HEAT_PUMP,
                capacity_kw=350.0,
                environment_id=env.id,
            ),
            Asset(
                name="Biomass CHP",
                asset_type=AssetType.CHP,
                capacity_kw=450.0,
                environment_id=env.id,
            ),
            Asset(
                name="Backup Thermal Boiler",
                asset_type=AssetType.BOILER,
                capacity_kw=500.0,
                environment_id=env.id,
            ),
        ]
    )
    await db.commit()
    await db.refresh(env)
    return env


@pytest.mark.asyncio
async def test_revenue_stack_preset_endpoint(auth_client: AsyncClient) -> None:
    """POST /revenue-stack with labelled sample preset returns reconciled positive uplift."""
    resp = await auth_client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={
            "sample_preset": "se_bengtsfors_3500kwh_fcr_afrr",
            "horizon_steps": 24,
            "fcr_ler_duration_h": 0.5,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "sample_preset"
    assert body["feasible"] is True
    assert body["energy_reconciled"] is True
    assert body["revenue_reconciled"] is True
    assert body["stacking_uplift_eur"] > 0.0
    assert body["net_value_eur"] > body["da_only_net_value_eur"]
    assert len(body["timeseries"]["p_fcr_kw"]) == 24
    assert len(body["timeseries"]["soc_kwh"]) == 24


@pytest.mark.asyncio
async def test_revenue_stack_hydrates_db_environment_bess(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    """POST /revenue-stack hydrates BATTERY assets and LEC transformer limit from DB."""
    env = await _create_owned_environment_with_assets(db, auth_client)

    resp = await auth_client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={"environment_id": env.id, "horizon_steps": 24},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "database_bess_with_market_prices"
    assert body["environment_id"] == env.id
    assert body["environment_name"] == "Bengtsfors Integration Park"
    assert body["country"] == "SE"
    assert body["bess_summary"]["energy_capacity_kwh"] == pytest.approx(3000.0)
    assert body["bess_summary"]["p_discharge_max_kw"] == pytest.approx(1500.0)
    assert body["bess_summary"]["grid_export_limit_kw"] == pytest.approx(2500.0)
    assert body["revenue_reconciled"] is True
    assert body["energy_reconciled"] is True
    assert body["feasible"] is True


@pytest.mark.asyncio
async def test_portfolio_prequalification_hydrates_db_assets_and_runs_dispatch(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    """POST /portfolio-prequalification hydrates electrical DERs, excludes BOILER, and runs dispatch."""
    env = await _create_owned_environment_with_assets(db, auth_client)

    resp = await auth_client.post(
        "/api/v1/ancillary-markets/portfolio-prequalification",
        json={
            "environment_id": env.id,
            "confidence_level": 0.95,
            "run_sample_activation": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "database_assets_with_entsoe_defaults"
    assert body["environment_id"] == env.id
    assert len(body["included_assets"]) == 6
    assert len(body["excluded_assets"]) == 1
    assert body["excluded_assets"][0]["asset_type"] == "BOILER"

    fc = body["firm_capacity"]
    assert fc["total_installed_kw"] == pytest.approx(3000.0)
    assert fc["achieved_confidence"] >= 0.95
    assert fc["pooling_gain_kw"] >= 0.0

    pq = body["prequalification"]
    assert pq["products"]["fcr"]["prequalified"] is True
    assert pq["products"]["afrr"]["prequalified"] is True
    assert pq["products"]["mfrr"]["prequalified"] is True

    disp = body["dispatch"]
    assert disp is not None
    assert disp["comparison"]["activation_cost_savings_eur"] >= -1e-9
    assert (
        disp["merit_order"]["activation_cost_eur"]
        <= disp["pro_rata"]["activation_cost_eur"] + 1e-9
    )


@pytest.mark.asyncio
async def test_foreign_environment_returns_404(
    auth_client: AsyncClient,
    db: AsyncSession,
) -> None:
    """Accessing another user's environment_id returns HTTP 404 on both endpoints."""
    env = await _create_owned_environment_with_assets(db, auth_client)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-user-{uid}@example.com",
                "password": "otherpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code == 201
        other_client.headers.update(
            {"Authorization": f"Bearer {reg.json()['access_token']}"}
        )

        r1 = await other_client.post(
            "/api/v1/ancillary-markets/revenue-stack",
            json={"environment_id": env.id},
        )
        assert r1.status_code == 404

        r2 = await other_client.post(
            "/api/v1/ancillary-markets/portfolio-prequalification",
            json={"environment_id": env.id},
        )
        assert r2.status_code == 404


@pytest.mark.asyncio
async def test_endpoints_require_authentication(client: AsyncClient) -> None:
    """Unauthenticated requests are rejected with HTTP 401."""
    r1 = await client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={"sample_preset": "se_bengtsfors_3500kwh_fcr_afrr"},
    )
    assert r1.status_code == 401

    r2 = await client.post(
        "/api/v1/ancillary-markets/portfolio-prequalification",
        json={"sample_preset": "se_bengtsfors_mixed_vpp"},
    )
    assert r2.status_code == 401


@pytest.mark.asyncio
async def test_invalid_payloads_return_422(auth_client: AsyncClient) -> None:
    """Invalid FCR block alignment, non-finite JSON, and unknown keys return HTTP 422."""
    r_block = await auth_client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={
            "sample_preset": "se_bengtsfors_3500kwh_fcr_afrr",
            "dt_hours": 1.5,
            "fcr_block_hours": 4.0,
            "enforce_fcr_blocks": True,
        },
    )
    assert r_block.status_code == 422

    r_nan = await auth_client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={"degradation_eur_per_kwh": "NaN"},
    )
    assert r_nan.status_code == 422

    r_inf = await auth_client.post(
        "/api/v1/ancillary-markets/revenue-stack",
        json={"degradation_eur_per_kwh": "Infinity"},
    )
    assert r_inf.status_code == 422

    r_extra = await auth_client.post(
        "/api/v1/ancillary-markets/portfolio-prequalification",
        json={"sample_preset": "se_bengtsfors_mixed_vpp", "unknown_field": 1},
    )
    assert r_extra.status_code == 422
