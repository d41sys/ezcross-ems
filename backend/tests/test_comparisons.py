from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from typing import Any

from httpx import AsyncClient


async def _setup_building(client: AsyncClient) -> tuple[dict[str, str], int]:
    register = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "comparison@example.com",
            "password": "password123",
            "name": "Comparison User",
        },
    )
    assert register.status_code == 201, register.text
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}

    env = await client.post(
        "/api/v1/environments",
        json={
            "name": "Comparison Environment",
            "environment_type": "BUILDING",
            "country": "NL",
            "latitude": 52.37,
            "longitude": 4.89,
        },
        headers=headers,
    )
    assert env.status_code == 201, env.text

    building = await client.post(
        f"/api/v1/environments/{env.json()['id']}/buildings",
        json={
            "name": "Comparison Building",
            "building_type": "OFFICE",
            "floor_area_m2": 1200,
            "num_floors": 3,
            "electricity_demand_kwh_m2_yr": 95,
        },
        headers=headers,
    )
    assert building.status_code == 201, building.text
    return headers, building.json()["id"]


def _make_hourly_csv(
    column_name: str,
    *,
    start: datetime = datetime(2021, 1, 1),
    hours: int = 8760,
    base_value: float,
    delimiter: str = ",",
) -> bytes:
    rows = [delimiter.join(["timestamp", column_name])]
    for offset in range(hours):
        timestamp = start + timedelta(hours=offset)
        rows.append(
            delimiter.join(
                [
                    f"{timestamp:%Y-%m-%d %H:%M:%S}",
                    f"{base_value + (offset % 24) * 0.1:.2f}",
                ]
            )
        )
    return "\n".join(rows).encode("utf-8")


async def test_upload_building_profiles_and_list_available_years(
    client: AsyncClient,
) -> None:
    headers, building_id = await _setup_building(client)

    demand_response = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/demand",
        headers=headers,
        files={
            "file": (
                "demand.csv",
                BytesIO(_make_hourly_csv("demand_kw", base_value=40.0)),
                "text/csv",
            )
        },
    )

    assert demand_response.status_code == 201, demand_response.text
    demand_payload = demand_response.json()
    assert demand_payload["kind"] == "demand"
    assert demand_payload["year"] == 2021
    assert demand_payload["row_count"] == 8760
    assert len(demand_payload["preview"]) == 24

    pv_response = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/pv",
        headers=headers,
        files={
            "file": (
                "pv.csv",
                BytesIO(_make_hourly_csv("pv_kw", base_value=5.0)),
                "text/csv",
            )
        },
    )

    assert pv_response.status_code == 201, pv_response.text
    pv_payload = pv_response.json()
    assert pv_payload["kind"] == "pv"
    assert pv_payload["year"] == 2021
    assert pv_payload["row_count"] == 8760
    assert len(pv_payload["preview"]) == 24

    profiles_response = await client.get(
        f"/api/v1/buildings/{building_id}/profiles",
        headers=headers,
    )

    assert profiles_response.status_code == 200, profiles_response.text
    assert profiles_response.json() == [
        {"kind": "demand", "year": 2021, "row_count": 8760},
        {"kind": "pv", "year": 2021, "row_count": 8760},
    ]


async def test_upload_profile_accepts_semicolon_delimited_timestamps(
    client: AsyncClient,
) -> None:
    headers, building_id = await _setup_building(client)

    response = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/demand",
        headers=headers,
        files={
            "file": (
                "demand-semicolon.csv",
                BytesIO(
                    _make_hourly_csv(
                        "demand_kw",
                        base_value=35.0,
                        delimiter=";",
                    )
                ),
                "text/csv",
            )
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["year"] == 2021


async def test_create_comparison_requires_uploaded_profiles(
    client: AsyncClient,
) -> None:
    headers, building_id = await _setup_building(client)

    response = await client.post(
        f"/api/v1/buildings/{building_id}/comparisons",
        headers=headers,
        json={
            "year": 2021,
            "pv_factor": 3.0,
            "bat_capacity_kwh": 200.0,
            "bat_power_kw": 100.0,
            "soc_min": 0.2,
            "soc_max": 0.9,
            "soc_initial": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "power_contract_kw": 100.0,
            "mpc_horizon_hours": 24,
            "mpc_step_hours": 4,
        },
    )

    assert response.status_code == 422, response.text
    assert (
        response.json()["detail"]
        == "Demand and PV profiles must be uploaded before running a comparison"
    )


async def test_create_comparison_enqueues_background_task(
    client: AsyncClient,
    monkeypatch: Any,
) -> None:
    headers, building_id = await _setup_building(client)

    for kind, column_name, base_value in (
        ("demand", "demand_kw", 35.0),
        ("pv", "pv_kw", 4.0),
    ):
        upload = await client.post(
            f"/api/v1/buildings/{building_id}/profiles/{kind}",
            headers=headers,
            files={
                "file": (
                    f"{kind}.csv",
                    BytesIO(_make_hourly_csv(column_name, base_value=base_value)),
                    "text/csv",
                )
            },
        )
        assert upload.status_code == 201, upload.text

    class DummyAsyncResult:
        id = "celery-task-123"

    def _fake_delay(comparison_id: int) -> DummyAsyncResult:
        assert comparison_id > 0
        return DummyAsyncResult()

    monkeypatch.setattr(
        "app.api.v1.endpoints.comparisons.run_comparison_task.delay",
        _fake_delay,
    )

    response = await client.post(
        f"/api/v1/buildings/{building_id}/comparisons",
        headers=headers,
        json={
            "year": 2021,
            "pv_factor": 2.5,
            "bat_capacity_kwh": 150.0,
            "bat_power_kw": 80.0,
            "soc_min": 0.2,
            "soc_max": 0.9,
            "soc_initial": 0.5,
            "charge_efficiency": 0.95,
            "discharge_efficiency": 0.95,
            "power_contract_kw": 120.0,
            "mpc_horizon_hours": 24,
            "mpc_step_hours": 4,
        },
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["building_id"] == building_id
    assert payload["status"] == "PENDING"
    assert payload["task_id"] == "celery-task-123"

    listing = await client.get(
        f"/api/v1/buildings/{building_id}/comparisons",
        headers=headers,
    )
    assert listing.status_code == 200, listing.text
    assert len(listing.json()) == 1
    assert listing.json()[0]["task_id"] == "celery-task-123"
