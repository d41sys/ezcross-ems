"""Integration tests for /api/v1/grid-congestion/* endpoints with PostgreSQL DB hydration."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType
from app.models.lec import LEC


def _feeder_payload(
    *, environment_id: int | None = None, s_rated_kva: float | None = 400.0
) -> dict[str, Any]:
    feeder: dict[str, Any] = {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.02,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "buses": [
            {"id": "SUB", "is_slack": True},
            {"id": "B1", "p_load_kw": 10.0, "q_load_kvar": 2.0},
            {"id": "B2", "p_load_kw": 8.0, "q_load_kvar": 1.5},
        ],
        "branches": [
            {
                "id": "L1",
                "from_bus": "SUB",
                "to_bus": "B1",
                "r_ohm_per_km": 0.206,
                "x_ohm_per_km": 0.080,
                "length_km": 0.20,
                "i_max_a": 250.0,
            },
            {
                "id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm_per_km": 0.320,
                "x_ohm_per_km": 0.082,
                "length_km": 0.25,
                "i_max_a": 190.0,
            },
        ],
    }
    if s_rated_kva is not None:
        feeder["s_rated_kva"] = s_rated_kva

    body: dict[str, Any] = {
        "feeder": feeder,
        "profiles": {
            "bus_loads_kw": {
                "B1": [12.0, 10.0, 15.0, 22.0],
                "B2": [8.0, 6.0, 10.0, 18.0],
            },
            "bus_pv_kw": {
                "B1": [0.0, 40.0, 50.0, 5.0],
                "B2": [0.0, 55.0, 75.0, 8.0],
            },
        },
        "dt_hours": 1.0,
        "volt_var_enabled": True,
    }
    if environment_id is not None:
        body["environment_id"] = environment_id
    return body


def _gopacs_payload(*, environment_id: int | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "congested_zone_id": "NL-EAST",
        "mtu_hours": 0.25,
        "art13_compensation_eur_per_mwh": 135.0,
        "idcons_mtus": [
            {
                "mtu_id": "MTU-1",
                "congestion_direction": "over_injection",
                "required_relief_mw": 3.0,
                "orders": [
                    {
                        "order_id": "B-1",
                        "zone_id": "NL-EAST",
                        "side": "buy",
                        "volume_mw": 3.0,
                        "price_eur_per_mwh": 30.0,
                    },
                    {
                        "order_id": "S-1",
                        "zone_id": "NL-WEST",
                        "side": "sell",
                        "volume_mw": 4.0,
                        "price_eur_per_mwh": 50.0,
                    },
                ],
            }
        ],
        "flexible_connections": [
            {
                "site_id": "SITE-A",
                "baseline_net_kw": [
                    0.0,
                    0.0,
                    -300.0,
                    -800.0,
                    -850.0,
                    -400.0,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                ],
                "p_export_limit_kw": [
                    800.0,
                    800.0,
                    800.0,
                    500.0,
                    500.0,
                    800.0,
                    800.0,
                    800.0,
                    800.0,
                    800.0,
                ],
                "p_firm_export_kw": 450.0,
                "non_firm_hour_budget_fraction": 0.25,
            }
        ],
    }
    if environment_id is not None:
        body["environment_id"] = environment_id
    return body


@pytest.mark.asyncio
async def test_grid_congestion_endpoints_require_authentication(
    client: AsyncClient,
) -> None:
    for path, body in (
        ("/api/v1/grid-congestion/feeder-hosting", _feeder_payload()),
        ("/api/v1/grid-congestion/gopacs-atr85", _gopacs_payload()),
        (
            "/api/v1/grid-congestion/cable-pooling",
            {
                "pv_dc_kw": [0.0, 300.0, 500.0],
                "grid_export_limit_kw": 250.0,
                "export_price_eur_per_kwh": [0.05, 0.02, 0.12],
            },
        ),
    ):
        resp = await client.post(path, json=body)
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_feeder_hosting_endpoint_hydrates_db_environment_context(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    db.add(
        Building(
            name="Office Block A",
            building_type=BuildingType.OFFICE,
            floor_area_m2=1800.0,
            environment_id=environment_id,
        )
    )
    db.add(
        LEC(
            name="Main Substation LEC",
            transformer_capacity_kw=315.0,
            environment_id=environment_id,
        )
    )
    await db.commit()

    resp = await auth_client.post(
        "/api/v1/grid-congestion/feeder-hosting",
        json=_feeder_payload(environment_id=environment_id, s_rated_kva=None),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    ctx = data["environment_context"]
    assert ctx["environment_id"] == environment_id
    assert ctx["data_source"] == "environment_hydrated"
    assert ctx["building_count"] == 1
    assert ctx["lec_transformer_capacity_kw"] == pytest.approx(315.0)
    assert data["baseline_delta"]["energy_reconciled"] is True
    assert data["baseline_delta"]["pv_hosting_uplift_kw"] > 0.0
    assert data["active_study"]["peak_transformer_loading_pct"] is not None


@pytest.mark.asyncio
async def test_gopacs_atr85_endpoint_returns_reconciled_study_and_savings(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    resp = await auth_client.post(
        "/api/v1/grid-congestion/gopacs-atr85",
        json=_gopacs_payload(environment_id=environment_id),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["environment_context"]["environment_id"] == environment_id
    assert data["all_reconciled"] is True
    assert data["all_sites_atr85_compliant"] is True
    assert data["baseline_delta"]["market_relief_mwh"] == pytest.approx(0.75)
    assert data["baseline_delta"]["contractual_atr85_relief_mwh"] == pytest.approx(0.65)
    assert data["baseline_delta"]["dso_cost_vs_art13_only_savings_eur"] > 0.0


@pytest.mark.asyncio
async def test_cable_pooling_endpoint_hydrates_pv_bess_and_lec_limit_from_db(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    db.add(
        LEC(
            name="Shared Export Point",
            transformer_capacity_kw=400.0,
            environment_id=environment_id,
        )
    )
    db.add(
        Asset(
            name="Roof Solar",
            asset_type=AssetType.SOLAR_PV,
            capacity_kw=600.0,
            environment_id=environment_id,
        )
    )
    db.add(
        Asset(
            name="Site BESS",
            asset_type=AssetType.BATTERY,
            capacity_kw=250.0,
            storage_kwh=800.0,
            environment_id=environment_id,
        )
    )
    await db.commit()

    # Omit grid_export_limit_kw, bess_energy_kwh, bess_power_kw, pv_installed_kwp
    # so they hydrate directly from the DB environment assets and LEC.
    resp = await auth_client.post(
        "/api/v1/grid-congestion/cable-pooling",
        json={
            "environment_id": environment_id,
            "pv_dc_kw": [0.0, 150.0, 480.0, 600.0, 540.0, 220.0, 0.0, 0.0],
            "wind_ac_kw": [180.0, 160.0, 200.0, 220.0, 210.0, 240.0, 260.0, 200.0],
            "export_price_eur_per_kwh": [
                0.08,
                0.06,
                -0.02,
                -0.03,
                0.05,
                0.12,
                0.15,
                0.10,
            ],
            "bess_coupling": "dc",
            "grid_expansion_capex_eur_per_kw": 320.0,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    ctx = data["environment_context"]
    assert ctx["data_source"] == "environment_hydrated"
    assert ctx["solar_pv_capacity_kw"] == pytest.approx(600.0)
    assert ctx["bess_power_kw"] == pytest.approx(250.0)
    assert ctx["bess_energy_kwh"] == pytest.approx(800.0)
    assert ctx["lec_transformer_capacity_kw"] == pytest.approx(400.0)

    kpis = data["cable_pooling_kpis"]
    assert kpis["effective_grid_connection_kw"] == pytest.approx(400.0)
    assert kpis["pv_installed_kwp"] == pytest.approx(600.0)
    assert data["baseline_delta"]["all_conserved"] is True
    assert data["baseline_delta"]["recovered_curtailment_mwh"] > 0.0
    assert data["baseline_delta"]["net_revenue_delta_eur"] > 0.0


@pytest.mark.asyncio
async def test_foreign_and_missing_environment_ids_return_404(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    # Missing ID -> 404
    missing_resp = await auth_client.post(
        "/api/v1/grid-congestion/feeder-hosting",
        json=_feeder_payload(environment_id=999999),
    )
    assert missing_resp.status_code == 404

    # Register a second user and verify foreign environment_id -> 404 across all 3 routes
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        uid = uuid.uuid4().hex[:8]
        reg = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-grid-{uid}@example.com",
                "password": "testpassword123",
                "name": "Other User",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        for path, body in (
            (
                "/api/v1/grid-congestion/feeder-hosting",
                _feeder_payload(environment_id=environment_id),
            ),
            (
                "/api/v1/grid-congestion/gopacs-atr85",
                _gopacs_payload(environment_id=environment_id),
            ),
            (
                "/api/v1/grid-congestion/cable-pooling",
                {
                    "environment_id": environment_id,
                    "pv_dc_kw": [0.0, 200.0],
                    "grid_export_limit_kw": 150.0,
                    "export_price_eur_per_kwh": [0.05, 0.10],
                },
            ),
        ):
            r = await other_client.post(path, json=body, headers=other_headers)
            assert r.status_code == 404, (
                f"Expected 404 on {path}, got {r.status_code}: {r.text}"
            )
