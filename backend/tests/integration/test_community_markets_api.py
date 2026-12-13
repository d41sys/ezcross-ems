"""HTTP integration tests for /api/v1/community-markets/* endpoints."""

from __future__ import annotations

import math

import pytest
from httpx import AsyncClient


def _p2p_payload(environment_id: int | None = None) -> dict[str, object]:
    payload: dict[str, object] = {
        "agents": [
            {
                "agent_id": "solar_villa",
                "load_kwh": [0.7, 0.8, 1.0, 1.1, 1.2, 1.5, 2.3, 1.7],
                "generation_kwh": [0.0, 0.6, 3.4, 5.2, 5.6, 4.0, 0.5, 0.0],
            },
            {
                "agent_id": "ev_commuter",
                "load_kwh": [1.0, 2.2, 3.8, 4.1, 3.6, 2.9, 2.0, 1.4],
                "generation_kwh": [0.0, 0.1, 0.4, 0.5, 0.4, 0.2, 0.0, 0.0],
            },
            {
                "agent_id": "row_house",
                "load_kwh": [0.9, 1.3, 2.0, 2.2, 2.1, 2.4, 2.8, 1.9],
                "generation_kwh": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            },
        ],
        "retail_price_eur_per_kwh": 0.34,
        "feed_in_tariff_eur_per_kwh": 0.08,
        "mechanism": "uniform",
        "k_factor": 0.5,
        "dt_hours": 1.0,
        "compare_all_mechanisms": True,
    }
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


def _tariff_payload(
    environment_id: int | None = None,
    *,
    num_customers: int = 4,
    include_coop: bool | None = True,
) -> dict[str, object]:
    customers = [
        {
            "customer_id": f"participant_{i + 1}",
            "load_kw": [1.0 + 0.2 * i, 1.4, 1.8, 2.0, 2.2, 2.6, 3.5, 2.3],
            "pv_generation_kw": (
                [0.0, 0.5, 2.8, 4.5, 4.8, 2.6, 0.3, 0.0]
                if i < num_customers // 2
                else [0.0] * 8
            ),
            "is_prosumer": i < num_customers // 2,
            "annual_income_eur": 65000.0 if i < num_customers // 2 else 34000.0,
        }
        for i in range(num_customers)
    ]
    payload: dict[str, object] = {
        "customers": customers,
        "dso_revenue_requirement_eur": 800.0,
        "dt_hours": 1.0,
        "benchmark_tariff": "coincident_peak_capacity",
    }
    if include_coop is not None:
        payload["include_cooperative_allocation"] = include_coop
    if environment_id is not None:
        payload["environment_id"] = environment_id
    return payload


@pytest.mark.asyncio
async def test_community_markets_require_authentication(client: AsyncClient) -> None:
    r1 = await client.post("/api/v1/community-markets/p2p-auction", json=_p2p_payload())
    r2 = await client.post(
        "/api/v1/community-markets/tariff-fairness", json=_tariff_payload()
    )
    assert r1.status_code in (401, 403)
    assert r2.status_code in (401, 403)


@pytest.mark.asyncio
async def test_p2p_auction_endpoint_happy_path_and_hydration(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    b_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        json={
            "name": "Solar Terrace 12",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 140.0,
        },
    )
    assert b_resp.status_code == 201
    b_id = b_resp.json()["id"]

    a_resp = await auth_client.post(
        f"/api/v1/environments/{environment_id}/assets",
        json={
            "name": "Rooftop PV 6kW",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 6.0,
            "building_id": b_id,
        },
    )
    assert a_resp.status_code == 201

    resp = await auth_client.post(
        "/api/v1/community-markets/p2p-auction",
        json=_p2p_payload(environment_id=environment_id),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["total_p2p_traded_kwh"] > 0.0
    assert data["p2p_community_bill_eur"] <= data["baseline_community_bill_eur"] + 1e-9
    assert data["invariants"]["all_periods_volume_balanced"] is True
    assert data["invariants"]["all_periods_individually_rational"] is True
    assert len(data["mechanism_comparison"]) == 3
    assert data["hydrated_from_environment"]["environment_id"] == environment_id
    assert data["hydrated_from_environment"]["buildings_found"] == 1
    assert data["agent_summaries"][0]["label"] == "Solar Terrace 12"
    assert data["agent_summaries"][0]["has_pv"] is True


@pytest.mark.asyncio
async def test_tariff_fairness_endpoint_happy_path_and_shapley(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    resp = await auth_client.post(
        "/api/v1/community-markets/tariff-fairness",
        json=_tariff_payload(environment_id=environment_id, num_customers=4),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["all_revenue_adequate"] is True
    assert len(data["scorecard"]) == 6
    assert data["hydrated_from_environment"]["environment_id"] == environment_id

    coop = data["cooperative_allocation"]
    assert coop is not None
    shapley_sum = math.fsum(coop["shapley"]["allocation_vector"])
    assert math.isclose(
        shapley_sum, coop["grand_coalition_cost_eur"], rel_tol=1e-9, abs_tol=1e-7
    )


@pytest.mark.asyncio
async def test_foreign_or_missing_environment_returns_404(
    auth_client: AsyncClient,
) -> None:
    r1 = await auth_client.post(
        "/api/v1/community-markets/p2p-auction",
        json=_p2p_payload(environment_id=999999),
    )
    r2 = await auth_client.post(
        "/api/v1/community-markets/tariff-fairness",
        json=_tariff_payload(environment_id=999999),
    )
    assert r1.status_code == 404
    assert r2.status_code == 404


@pytest.mark.asyncio
async def test_validation_guards_retail_below_fit_and_coop_over_12(
    auth_client: AsyncClient,
) -> None:
    bad_p2p = _p2p_payload()
    bad_p2p["retail_price_eur_per_kwh"] = 0.05
    bad_p2p["feed_in_tariff_eur_per_kwh"] = 0.12
    r1 = await auth_client.post("/api/v1/community-markets/p2p-auction", json=bad_p2p)
    assert r1.status_code == 422

    bad_coop = _tariff_payload(num_customers=13, include_coop=True)
    r2 = await auth_client.post(
        "/api/v1/community-markets/tariff-fairness", json=bad_coop
    )
    assert r2.status_code == 422


@pytest.mark.asyncio
async def test_raw_json_nan_and_infinity_return_422_not_500(
    auth_client: AsyncClient,
) -> None:
    raw_p2p_nan = (
        b'{"agents": ['
        b'{"agent_id": "a1", "load_kwh": [1, 2, 3, 4], "generation_kwh": [0, 1, 2, 0]},'
        b'{"agent_id": "a2", "load_kwh": [2, 2, 2, 2], "generation_kwh": [0, 0, 0, 0]}'
        b'], "retail_price_eur_per_kwh": NaN, "feed_in_tariff_eur_per_kwh": 0.08}'
    )
    r1 = await auth_client.post(
        "/api/v1/community-markets/p2p-auction",
        content=raw_p2p_nan,
        headers={"Content-Type": "application/json"},
    )
    assert r1.status_code == 422

    raw_tariff_inf = (
        b'{"customers": ['
        b'{"customer_id": "c1", "load_kw": [1, 2, 3, 4], "pv_generation_kw": [0, 1, 2, 0], "is_prosumer": true},'
        b'{"customer_id": "c2", "load_kw": [2, 2, 2, 2], "pv_generation_kw": [0, 0, 0, 0], "is_prosumer": false}'
        b'], "dso_revenue_requirement_eur": Infinity}'
    )
    r2 = await auth_client.post(
        "/api/v1/community-markets/tariff-fairness",
        content=raw_tariff_inf,
        headers={"Content-Type": "application/json"},
    )
    assert r2.status_code == 422
