"""Async API integration tests for structured tariff profiles, CSV import, and billing."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient


async def _register_user_headers(client: AsyncClient, prefix: str) -> dict[str, str]:
    uid = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{prefix}-{uid}@example.com",
            "password": "testpassword123",
            "name": f"{prefix} User",
        },
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.mark.asyncio
async def test_tariff_crud_and_idor_isolation(client: AsyncClient) -> None:
    user_a = await _register_user_headers(client, "tariff-a")
    user_b = await _register_user_headers(client, "tariff-b")

    # Create ToU tariff as user A
    create_resp = await client.post(
        "/api/v1/tariffs",
        headers=user_a,
        json={
            "name": "NL Evening Peak ToU",
            "country": "NL",
            "tariff_type": "tou_windows",
            "demand_charge_eur_per_kw": 6.5,
            "fixed_monthly_eur": 24.0,
            "feed_in_eur_per_kwh": 0.07,
            "config_json": {
                "base_rate_eur_per_kwh": 0.16,
                "windows": [
                    {
                        "label": "Peak",
                        "start_hour": 17,
                        "end_hour": 21,
                        "rate_eur_per_kwh": 0.38,
                    }
                ],
            },
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    tariff_id = created["id"]
    assert created["name"] == "NL Evening Peak ToU"
    assert created["country"] == "NL"
    assert created["tariff_type"] == "tou_windows"
    assert created["demand_charge_eur_per_kw"] == 6.5

    # List returns created tariff for owner, empty for user B
    list_a = await client.get("/api/v1/tariffs", headers=user_a)
    assert list_a.status_code == 200
    assert [t["id"] for t in list_a.json()] == [tariff_id]

    list_b = await client.get("/api/v1/tariffs", headers=user_b)
    assert list_b.status_code == 200
    assert list_b.json() == []

    # Cross-tenant IDOR on GET / PATCH / DELETE / evaluate / compare returns 404
    assert (
        await client.get(f"/api/v1/tariffs/{tariff_id}", headers=user_b)
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/tariffs/{tariff_id}",
            headers=user_b,
            json={"name": "Hijacked"},
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/tariffs/{tariff_id}", headers=user_b)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/tariffs/{tariff_id}/evaluate",
            headers=user_b,
            json={"import_kw": [2.0] * 24},
        )
    ).status_code == 404

    # Owner can update and delete
    patch_resp = await client.patch(
        f"/api/v1/tariffs/{tariff_id}",
        headers=user_a,
        json={"name": "NL Updated ToU", "demand_charge_eur_per_kw": 8.0},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "NL Updated ToU"
    assert patch_resp.json()["demand_charge_eur_per_kw"] == 8.0

    del_resp = await client.delete(f"/api/v1/tariffs/{tariff_id}", headers=user_a)
    assert del_resp.status_code == 204
    assert (
        await client.get(f"/api/v1/tariffs/{tariff_id}", headers=user_a)
    ).status_code == 404


@pytest.mark.asyncio
async def test_tariff_csv_import_json_and_multipart(auth_client: AsyncClient) -> None:
    csv_body = (
        "timestamp,import_price_eur_kwh,export_price_eur_kwh\n"
        "2026-06-01T00:00:00Z,0.11,0.05\n"
        "2026-06-01T01:00:00Z,0.10,0.05\n"
        "2026-06-01T02:00:00Z,0.35,0.09\n"
        "2026-06-01T03:00:00Z,0.28,0.08\n"
    )

    # JSON import
    json_resp = await auth_client.post(
        "/api/v1/tariffs/import-csv",
        json={
            "name": "EPEX Day-Ahead Strip",
            "country": "NL",
            "csv_content": csv_body,
            "demand_charge_eur_per_kw": 4.0,
            "feed_in_eur_per_kwh": 0.06,
        },
    )
    assert json_resp.status_code == 201, json_resp.text
    payload = json_resp.json()
    assert payload["row_count"] == 4
    assert payload["price_unit_detected"] == "eur_per_kwh"
    assert payload["has_export_prices"] is True
    assert payload["tariff"]["tariff_type"] == "dynamic_strip"
    assert payload["min_price_eur_per_kwh"] == pytest.approx(0.10)
    assert payload["max_price_eur_per_kwh"] == pytest.approx(0.35)

    # Multipart upload with EUR/MWh prices
    mwh_csv = b"timestamp,price_eur_mwh\n2026-06-01T00:00:00Z,95.0\n2026-06-01T01:00:00Z,210.0\n"
    mp_resp = await auth_client.post(
        "/api/v1/tariffs/import-csv",
        data={"name": "NordPool SE3 Strip", "country": "SE"},
        files={"file": ("se3.csv", mwh_csv, "text/csv")},
    )
    assert mp_resp.status_code == 201, mp_resp.text
    mp_payload = mp_resp.json()
    assert mp_payload["price_unit_detected"] == "eur_per_mwh"
    assert mp_payload["row_count"] == 2
    assert mp_payload["tariff"]["country"] == "SE"

    # Invalid CSV returns 422
    bad_resp = await auth_client.post(
        "/api/v1/tariffs/import-csv",
        json={
            "name": "Broken Strip",
            "country": "BE",
            "csv_content": "timestamp,import_price_eur_kwh\n00:00,not_a_number\n",
        },
    )
    assert bad_resp.status_code == 422


@pytest.mark.asyncio
async def test_tariff_evaluate_and_compare_across_countries(
    auth_client: AsyncClient,
) -> None:
    baseline_import = [3.0] * 17 + [16.0, 15.0, 12.0] + [3.0] * 4
    controlled_import = [5.0, 5.0] + [3.0] * 15 + [8.0, 8.0, 7.0] + [3.0] * 4
    # In some hours energy went both ways.
    export_kw = [0.0] * 11 + [3.0, 2.0, 1.0] + [0.0] * 10

    cases = [
        (
            "NL kWmax",
            "NL",
            "nl_kwmax",
            38.0,
            {"contracted_kw": 10.0, "saldering_ratio": 0.5},
        ),
        ("BE VREG", "BE", "be_vreg", 41.0, {"min_billing_peak_kw": 2.5}),
        (
            "SE Effektavgift",
            "SE",
            "se_effektavgift",
            7.5,
            {"top_k": 3, "off_peak_weight": 0.5},
        ),
        (
            "ToU Demand",
            "NL",
            "tou_windows",
            10.0,
            {
                "base_rate_eur_per_kwh": 0.14,
                "windows": [
                    {
                        "label": "Peak",
                        "start_hour": 17,
                        "end_hour": 21,
                        "rate_eur_per_kwh": 0.36,
                    }
                ],
            },
        ),
    ]

    for name, country, tariff_type, demand_charge, config_json in cases:
        create = await auth_client.post(
            "/api/v1/tariffs",
            json={
                "name": name,
                "country": country,
                "tariff_type": tariff_type,
                "demand_charge_eur_per_kw": demand_charge,
                "fixed_monthly_eur": 20.0,
                "feed_in_eur_per_kwh": 0.07,
                "config_json": config_json,
            },
        )
        assert create.status_code == 201, create.text
        tid = create.json()["id"]

        eval_resp = await auth_client.post(
            f"/api/v1/tariffs/{tid}/evaluate",
            json={
                "import_kw": baseline_import,
                "export_kw": export_kw,
                "dt_hours": 1.0,
            },
        )
        assert eval_resp.status_code == 200, eval_resp.text
        eval_data = eval_resp.json()
        assert eval_data["reconciled"] is True
        assert eval_data["peak_import_kw"] == pytest.approx(16.0)
        assert eval_data["capacity_peak_cost_eur"] > 0.0
        assert eval_data["total_bill_eur"] > 0.0

        cmp_resp = await auth_client.post(
            f"/api/v1/tariffs/{tid}/compare",
            json={
                "baseline_import_kw": baseline_import,
                "controlled_import_kw": controlled_import,
                "baseline_export_kw": export_kw,
                "controlled_export_kw": export_kw,
                "dt_hours": 1.0,
            },
        )
        assert cmp_resp.status_code == 200, cmp_resp.text
        cmp_data = cmp_resp.json()
        # The same load costs the same on both pages.
        assert cmp_data["baseline"]["total_bill_eur"] == eval_data["total_bill_eur"]
        assert cmp_data["baseline"]["total_import_kwh"] == eval_data["total_import_kwh"]
        assert cmp_data["reconciled"] is True
        assert cmp_data["peak_demand_reduction_kw"] == pytest.approx(8.0)
        assert cmp_data["capacity_charge_savings_eur"] > 0.0
        assert cmp_data["total_savings_eur"] > 0.0
        assert cmp_data["total_savings_pct"] > 0.0
        assert (
            cmp_data["controlled"]["total_bill_eur"]
            < cmp_data["baseline"]["total_bill_eur"]
        )
