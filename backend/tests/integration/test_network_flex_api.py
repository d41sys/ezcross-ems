"""Integration tests for /api/v1/network-flex/* endpoints."""

from __future__ import annotations

import math
from typing import Any

from httpx import ASGITransport, AsyncClient

from app.main import app


def _sample_admm_body(
    *, environment_id: int | None = None, pcc_s_max_kva: float | None = 65.0
) -> dict[str, Any]:
    horizon = 12
    pv_shape = [
        max(0.0, math.sin(math.pi * (h - 2) / 8.0)) if 2 <= h <= 10 else 0.0
        for h in range(horizon)
    ]
    feeder: dict[str, Any] = {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.0,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "buses": [
            {"bus_id": "B0", "is_slack": True},
            {"bus_id": "B1", "is_slack": False},
            {"bus_id": "B2", "is_slack": False},
            {"bus_id": "B3", "is_slack": False},
        ],
        "branches": [
            {
                "branch_id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.14,
                "x_ohm": 0.06,
                "s_max_kva": 46.0,
            },
            {
                "branch_id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.18,
                "x_ohm": 0.08,
                "s_max_kva": 32.0,
            },
            {
                "branch_id": "L3",
                "from_bus": "B2",
                "to_bus": "B3",
                "r_ohm": 0.24,
                "x_ohm": 0.10,
                "s_max_kva": 20.0,
            },
        ],
    }
    if pcc_s_max_kva is not None:
        feeder["pcc_s_max_kva"] = pcc_s_max_kva

    body: dict[str, Any] = {
        "feeder": feeder,
        "buildings": [
            {
                "building_id": "b1",
                "bus_id": "B1",
                "demand_kw": [6.0] * horizon,
                "pv_kw": [round(18.0 * p, 3) for p in pv_shape],
                "bess": {
                    "capacity_kwh": 20.0,
                    "max_charge_kw": 8.0,
                    "max_discharge_kw": 8.0,
                },
                "inverter_s_max_kva": 22.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
            {
                "building_id": "b2",
                "bus_id": "B2",
                "demand_kw": [5.0] * horizon,
                "pv_kw": [round(24.0 * p, 3) for p in pv_shape],
                "bess": {
                    "capacity_kwh": 25.0,
                    "max_charge_kw": 10.0,
                    "max_discharge_kw": 10.0,
                },
                "inverter_s_max_kva": 28.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
            {
                "building_id": "b3",
                "bus_id": "B3",
                "demand_kw": [4.0] * horizon,
                "pv_kw": [round(30.0 * p, 3) for p in pv_shape],
                "bess": {
                    "capacity_kwh": 30.0,
                    "max_charge_kw": 12.0,
                    "max_discharge_kw": 12.0,
                },
                "inverter_s_max_kva": 34.0,
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.02,
            },
        ],
        "import_price_eur_per_kwh": [0.24] * horizon,
        "export_price_eur_per_kwh": 0.09,
    }
    if environment_id is not None:
        body["environment_id"] = environment_id
    return body


def _sample_pq_for_body(
    *, environment_id: int | None = None, pcc_s_max_kva: float | None = 75.0
) -> dict[str, Any]:
    feeder: dict[str, Any] = {
        "v_nom_kv": 0.4,
        "v_slack_pu": 1.0,
        "v_min_pu": 0.90,
        "v_max_pu": 1.10,
        "buses": [
            {"bus_id": "B0", "is_slack": True},
            {"bus_id": "B1", "is_slack": False},
            {"bus_id": "B2", "is_slack": False},
        ],
        "branches": [
            {
                "branch_id": "L1",
                "from_bus": "B0",
                "to_bus": "B1",
                "r_ohm": 0.14,
                "x_ohm": 0.06,
                "s_max_kva": 48.0,
            },
            {
                "branch_id": "L2",
                "from_bus": "B1",
                "to_bus": "B2",
                "r_ohm": 0.22,
                "x_ohm": 0.09,
                "s_max_kva": 24.0,
            },
        ],
    }
    if pcc_s_max_kva is not None:
        feeder["pcc_s_max_kva"] = pcc_s_max_kva

    body: dict[str, Any] = {
        "feeder": feeder,
        "ders": [
            {
                "der_id": "der_1",
                "bus_id": "B1",
                "p_min_kw": -20.0,
                "p_max_kw": 15.0,
                "s_rated_kva": 24.0,
                "p_base_kw": 4.0,
            },
            {
                "der_id": "der_2",
                "bus_id": "B2",
                "p_min_kw": -24.0,
                "p_max_kw": 16.0,
                "s_rated_kva": 28.0,
                "p_base_kw": 3.0,
            },
        ],
        "n_directions": 24,
    }
    if environment_id is not None:
        body["environment_id"] = environment_id
    return body


async def test_admm_opf_and_pq_for_with_environment_lec_hydration(
    auth_client: AsyncClient,
) -> None:
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Dutch LV LEC",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code == 201
    env_id = int(env_resp.json()["id"])

    lec_resp = await auth_client.post(
        f"/api/v1/environments/{env_id}/lecs",
        json={
            "name": "Feeder A",
            "transformer_capacity_kw": 80.0,
        },
    )
    assert lec_resp.status_code == 201

    admm_resp = await auth_client.post(
        "/api/v1/network-flex/admm-opf",
        json=_sample_admm_body(environment_id=env_id, pcc_s_max_kva=None),
    )
    assert admm_resp.status_code == 200, admm_resp.text
    admm_data = admm_resp.json()
    assert admm_data["data_source"] == "database_environment_with_user_feeder"
    assert admm_data["hydrated_pcc_s_max_kva"] == 80.0
    assert admm_data["converged"] is True
    assert admm_data["centralized_reference"]["admm_vs_centralized_rel_gap"] < 1e-4
    assert admm_data["network_aware"]["voltage_violations"] == 0
    assert admm_data["network_aware"]["thermal_violations"] == 0
    assert admm_data["baseline_delta"]["voltage_violations_eliminated"] > 0

    for_resp = await auth_client.post(
        "/api/v1/network-flex/pq-for",
        json=_sample_pq_for_body(environment_id=env_id, pcc_s_max_kva=None),
    )
    assert for_resp.status_code == 200, for_resp.text
    for_data = for_resp.json()
    assert for_data["data_source"] == "database_environment_with_user_feeder"
    assert for_data["hydrated_pcc_s_max_kva"] == 80.0
    assert for_data["network_aware_for"]["all_vertices_feasible"] is True
    assert (
        for_data["baseline_delta"]["network_aware_area_kva2"]
        <= for_data["baseline_delta"]["copper_plate_area_kva2"]
    )
    assert for_data["baseline_delta"]["for_area_shrink_pct"] > 0.0


async def test_network_flex_requires_auth_and_enforces_404_ownership(
    auth_client: AsyncClient,
) -> None:
    # Create an environment owned by auth_client
    env_resp = await auth_client.post(
        "/api/v1/environments",
        json={
            "name": "Private LEC",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_resp.status_code == 201
    env_id = int(env_resp.json()["id"])

    # Unauthenticated request -> 401
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as anon:
        unauth = await anon.post(
            "/api/v1/network-flex/pq-for",
            json=_sample_pq_for_body(),
        )
        assert unauth.status_code == 401

        # Second registered user cannot hydrate auth_client's environment -> 404
        reg = await anon.post(
            "/api/v1/auth/register",
            json={
                "email": "second-user-nf@example.com",
                "password": "testpassword123",
                "name": "Second User",
            },
        )
        assert reg.status_code == 201
        other_headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        foreign_admm = await anon.post(
            "/api/v1/network-flex/admm-opf",
            headers=other_headers,
            json=_sample_admm_body(environment_id=env_id),
        )
        assert foreign_admm.status_code == 404

        foreign_for = await anon.post(
            "/api/v1/network-flex/pq-for",
            headers=other_headers,
            json=_sample_pq_for_body(environment_id=env_id),
        )
        assert foreign_for.status_code == 404

    # Non-existent environment ID -> 404
    missing_resp = await auth_client.post(
        "/api/v1/network-flex/pq-for",
        json=_sample_pq_for_body(environment_id=999_999),
    )
    assert missing_resp.status_code == 404


async def test_network_flex_rejects_extra_fields_and_invalid_physics(
    auth_client: AsyncClient,
) -> None:
    # Extra field rejected by Pydantic extra="forbid"
    bad_extra = _sample_pq_for_body()
    bad_extra["unexpected_field"] = 123
    resp_extra = await auth_client.post(
        "/api/v1/network-flex/pq-for",
        json=bad_extra,
    )
    assert resp_extra.status_code == 422

    # Non-radial topology rejected cleanly with 422
    bad_topo = _sample_pq_for_body()
    bad_topo["feeder"]["buses"][0]["is_slack"] = False
    resp_topo = await auth_client.post(
        "/api/v1/network-flex/pq-for",
        json=bad_topo,
    )
    assert resp_topo.status_code == 422
