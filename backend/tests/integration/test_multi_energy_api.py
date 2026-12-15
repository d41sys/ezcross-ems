"""Integration tests for /api/v1/multi-energy/* endpoints against digires_test."""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import AssetType, BuildingType
from app.models.environment import Environment


async def _register_second_user_headers() -> dict[str, str]:
    unique = uuid.uuid4().hex[:8]
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other:
        resp = await other.post(
            "/api/v1/auth/register",
            json={
                "email": f"other-me-{unique}@example.com",
                "password": "testpassword123",
                "name": "Other User",
            },
        )
        assert resp.status_code == 201, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_multi_energy_endpoints_require_authentication(
    client: AsyncClient,
) -> None:
    r1 = await client.post(
        "/api/v1/multi-energy/thermal-flex",
        json={"floor_area_m2": 200.0, "t_out_c": [2.0] * 6},
    )
    r2 = await client.post(
        "/api/v1/multi-energy/sector-coupling",
        json={"horizon_steps": 6},
    )
    r3 = await client.post(
        "/api/v1/multi-energy/district-heating",
        json={
            "nodes": [
                {"id": "s", "type": "source"},
                {"id": "b", "type": "substation"},
            ],
            "segments": [
                {
                    "id": "p1",
                    "from_node": "s",
                    "to_node": "b",
                    "length_m": 100.0,
                    "inner_diameter_m": 0.1,
                }
            ],
            "substation_demands_kw": {"b": [50.0, 50.0]},
        },
    )
    assert r1.status_code in (401, 403)
    assert r2.status_code in (401, 403)
    assert r3.status_code in (401, 403)


@pytest.mark.asyncio
async def test_thermal_flex_hydrates_building_and_weather_from_db_and_blocks_foreign(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    building = Building(
        name="Chalmers Lab Wing",
        building_type=BuildingType.OFFICE,
        floor_area_m2=640.0,
        height_m=3.5,
        connected_to_network=True,
        environment_id=environment_id,
    )
    db.add(building)
    await db.execute(
        update(Environment)
        .where(Environment.id == environment_id)
        .values(weather_data={"t_out_c": [1.0, 1.5, 2.0, 3.0, 4.0, 3.5, 2.0, 1.0]})
    )
    await db.commit()
    await db.refresh(building)

    # Hydrate both floor_area_m2 and t_out_c directly from DB
    resp = await auth_client.post(
        "/api/v1/multi-energy/thermal-flex",
        json={
            "environment_id": environment_id,
            "building_id": building.id,
            "construction_class": "heavy",
            "max_heat_kw": 45.0,
            "dt_hours": 1.0,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "environment_db"
    assert body["is_sample"] is False
    assert body["environment_id"] == environment_id
    assert body["building_id"] == building.id
    assert body["parameters"]["floor_area_m2"] == pytest.approx(640.0)
    assert body["unit_conversions"]["max_heat_w"] == pytest.approx(45_000.0)
    assert body["unit_conversions"]["dt_seconds"] == pytest.approx(3_600.0)
    assert body["baseline_delta"]["energy_balance_reconciled"] is True
    assert body["baseline_delta"]["preheat_shift_kwh_th"] > 0.0
    assert body["baseline_delta"]["coasting_hours"] > 0.0
    assert len(body["series"]["t_op_c"]) == 8
    assert any("floor_area_m2=640.0" in n for n in body["hydration_notes"])
    assert any("weather_data" in n for n in body["hydration_notes"])

    # Foreign user gets 404 for both environment_id and building_id
    other_headers = await _register_second_user_headers()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other:
        foreign_env = await other.post(
            "/api/v1/multi-energy/thermal-flex",
            headers=other_headers,
            json={"environment_id": environment_id, "t_out_c": [2.0] * 4},
        )
        foreign_bldg = await other.post(
            "/api/v1/multi-energy/thermal-flex",
            headers=other_headers,
            json={"building_id": building.id, "t_out_c": [2.0] * 4},
        )
    assert foreign_env.status_code == 404
    assert foreign_bldg.status_code == 404


@pytest.mark.asyncio
async def test_sector_coupling_hydrates_db_assets_and_blocks_foreign(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    db.add_all(
        [
            Asset(
                name="Roof PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=120.0,
                environment_id=environment_id,
            ),
            Asset(
                name="Campus BESS",
                asset_type=AssetType.BATTERY,
                capacity_kw=60.0,
                storage_kwh=180.0,
                environment_id=environment_id,
            ),
            Asset(
                name="District HP",
                asset_type=AssetType.HEAT_PUMP,
                capacity_kw=90.0,
                environment_id=environment_id,
            ),
            Asset(
                name="Campus CHP",
                asset_type=AssetType.CHP,
                capacity_kw=40.0,
                environment_id=environment_id,
            ),
            Asset(
                name="Depot Charger",
                asset_type=AssetType.EV_CHARGER,
                capacity_kw=22.0,
                environment_id=environment_id,
            ),
        ]
    )
    await db.commit()

    resp = await auth_client.post(
        "/api/v1/multi-energy/sector-coupling",
        json={
            "environment_id": environment_id,
            "horizon_steps": 24,
            "dt_hours": 1.0,
            "base_electric_load_kw": 55.0,
            "thermal_demand_kw": 70.0,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "environment_db"
    assert body["is_sample"] is False
    assert set(body["active_subsystems"]) == {"bess", "heat_pump", "chp", "ev"}
    assert body["baseline_delta"]["energy_conserved"] is True
    assert body["baseline_delta"]["peak_flex_up_kw"] > 0.0
    assert body["baseline_delta"]["peak_flex_down_kw"] > 0.0
    assert body["baseline_delta"]["thermal_served_gain_kwh"] > 0.0
    assert len(body["flex_up_kw"]) == 24
    assert len(body["hydration_notes"]) >= 4

    # Foreign user gets 404
    other_headers = await _register_second_user_headers()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other:
        foreign = await other.post(
            "/api/v1/multi-energy/sector-coupling",
            headers=other_headers,
            json={"environment_id": environment_id, "horizon_steps": 12},
        )
    assert foreign.status_code == 404


@pytest.mark.asyncio
async def test_district_heating_endpoint_with_db_context_and_validation(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
) -> None:
    db.add_all(
        [
            Building(
                name="Connected Hall",
                building_type=BuildingType.OFFICE,
                floor_area_m2=1200.0,
                connected_to_network=True,
                environment_id=environment_id,
            ),
            Building(
                name="Off-Loop Shed",
                building_type=BuildingType.WAREHOUSE,
                floor_area_m2=400.0,
                connected_to_network=False,
                environment_id=environment_id,
            ),
        ]
    )
    await db.commit()

    payload = {
        "environment_id": environment_id,
        "nodes": [
            {"id": "source_plant", "type": "source"},
            {"id": "sub_north", "type": "substation"},
            {"id": "sub_south", "type": "substation"},
        ],
        "segments": [
            {
                "id": "seg_north",
                "from_node": "source_plant",
                "to_node": "sub_north",
                "length_m": 320.0,
                "inner_diameter_m": 0.12,
                "configuration": "twin",
            },
            {
                "id": "seg_south",
                "from_node": "source_plant",
                "to_node": "sub_south",
                "length_m": 280.0,
                "inner_diameter_m": 0.10,
                "configuration": "twin",
            },
        ],
        "substation_demands_kw": {
            "sub_north": [110.0] * 12,
            "sub_south": [85.0] * 12,
        },
        "supply_temp_c": 52.0,
        "return_temp_c": 28.0,
        "ground_temp_c": 10.0,
        "compare_3gdh_baseline": True,
    }

    resp = await auth_client.post(
        "/api/v1/multi-energy/district-heating",
        json=payload,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data_source"] == "environment_db"
    assert body["building_count"] == 2
    assert body["connected_to_network_count"] == 1
    assert body["energy_reconciled"] is True
    assert body["baseline_delta"]["network_generation"] == "4GDH"
    assert body["baseline_delta"]["baseline_generation"] == "3GDH"
    assert body["baseline_delta"]["heat_loss_reduction_kwh"] > 0.0
    assert body["baseline_delta"]["heat_loss_reduction_pct"] > 30.0
    assert len(body["segments"]) == 2
    assert body["timeseries"] is not None

    # Cyclic / invalid topology returns 422
    bad_payload = {
        "nodes": [
            {"id": "source_plant", "type": "source"},
            {"id": "sub_a", "type": "substation"},
        ],
        "segments": [
            {
                "id": "seg_1",
                "from_node": "source_plant",
                "to_node": "sub_a",
                "length_m": 100.0,
                "inner_diameter_m": 0.10,
            },
            {
                "id": "seg_cycle",
                "from_node": "sub_a",
                "to_node": "source_plant",
                "length_m": 100.0,
                "inner_diameter_m": 0.10,
            },
        ],
        "substation_demands_kw": {"sub_a": [50.0]},
    }
    bad_resp = await auth_client.post(
        "/api/v1/multi-energy/district-heating",
        json=bad_payload,
    )
    assert bad_resp.status_code == 422

    # Foreign environment_id returns 404
    other_headers = await _register_second_user_headers()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other:
        foreign = await other.post(
            "/api/v1/multi-energy/district-heating",
            headers=other_headers,
            json=payload,
        )
    assert foreign.status_code == 404
