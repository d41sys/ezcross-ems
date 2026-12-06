"""Unit and HTTP/DB integration tests for CSV import/export hardening (#187)."""

import csv
import math
from io import StringIO

import pytest
from httpx import AsyncClient

from app.services.import_export import (
    MAX_CSV_CHARS,
    _sanitize_csv_cell,
    export_assets_csv,
    export_buildings_csv,
    parse_assets_csv,
    parse_buildings_csv,
)

# ---------------------------------------------------------------------------
# Unit tests: export_assets_csv / export_buildings_csv / CWE-1236
# ---------------------------------------------------------------------------


def test_export_empty_lists_return_exact_headers() -> None:
    assert export_assets_csv([]) == "name,asset_type,capacity_kw,efficiency\n"
    assert (
        export_buildings_csv([])
        == "name,building_type,floor_area_m2,construction_year\n"
    )


@pytest.mark.parametrize(
    "payload",
    [
        "=CMD|' /C calc'!A0",
        "+1+1",
        "-2+3",
        "@SUM(1+1)",
        "\t=1+1",
        '  =HYPERLINK("http://evil.example","click")',
        "\r=1",
        "\n=1+1",
    ],
)
def test_export_assets_csv_neutralizes_formula_injection(payload: str) -> None:
    csv_text = export_assets_csv(
        [
            {
                "name": payload,
                "asset_type": "solar_pv",
                "capacity_kw": 12.5,
                "efficiency": 0.92,
            }
        ]
    )
    rows = list(csv.DictReader(StringIO(csv_text)))
    assert len(rows) == 1
    assert rows[0]["name"] == f"'{payload}"
    assert rows[0]["asset_type"] == "solar_pv"
    assert rows[0]["capacity_kw"] == "12.5"
    assert rows[0]["efficiency"] == "0.92"


@pytest.mark.parametrize(
    "payload",
    [
        "=CMD|' /C calc'!A0",
        "+2+2",
        "-1+1",
        "@SUM(A1:A2)",
        "\t+1",
        "   @IMPORTXML()",
        "\r+1",
    ],
)
def test_export_buildings_csv_neutralizes_formula_injection(payload: str) -> None:
    csv_text = export_buildings_csv(
        [
            {
                "name": payload,
                "building_type": "office",
                "floor_area_m2": 250.0,
                "construction_year": 2020,
            }
        ]
    )
    rows = list(csv.DictReader(StringIO(csv_text)))
    assert len(rows) == 1
    assert rows[0]["name"] == f"'{payload}"
    assert rows[0]["floor_area_m2"] == "250.0"
    assert rows[0]["construction_year"] == "2020"


def test_sanitize_csv_cell_preserves_numbers_and_handles_special_values() -> None:
    assert _sanitize_csv_cell(None) == ""
    assert _sanitize_csv_cell(True) == "True"
    assert _sanitize_csv_cell(False) == "False"
    assert _sanitize_csv_cell(12.5) == 12.5
    assert _sanitize_csv_cell(-42) == -42
    assert _sanitize_csv_cell(math.nan) == ""
    assert _sanitize_csv_cell(math.inf) == ""
    assert _sanitize_csv_cell(-math.inf) == ""
    assert _sanitize_csv_cell("'s-Hertogenbosch PV") == "'s-Hertogenbosch PV"
    assert _sanitize_csv_cell("Rooftop Solar") == "Rooftop Solar"


def test_export_accepts_narrow_typed_mappings_and_handles_non_finite() -> None:
    typed_assets: list[dict[str, str | float | None]] = [
        {
            "name": "PV Array",
            "asset_type": "solar_pv",
            "capacity_kw": 15.0,
            "efficiency": None,
        },
        {
            "name": "Bad Telemetry",
            "asset_type": "battery",
            "capacity_kw": float("nan"),
            "efficiency": float("inf"),
        },
    ]
    csv_text = export_assets_csv(typed_assets)
    rows = list(csv.DictReader(StringIO(csv_text)))
    assert rows[0] == {
        "name": "PV Array",
        "asset_type": "solar_pv",
        "capacity_kw": "15.0",
        "efficiency": "",
    }
    assert rows[1] == {
        "name": "Bad Telemetry",
        "asset_type": "battery",
        "capacity_kw": "",
        "efficiency": "",
    }


# ---------------------------------------------------------------------------
# Unit tests: parse_assets_csv
# ---------------------------------------------------------------------------


def test_parse_assets_csv_handles_bom_whitespace_headers_and_ragged_rows() -> None:
    csv_text = (
        "\ufeff name , asset_type , capacity_kw , efficiency \n"
        "Rooftop PV,solar_pv,25.5,0.88\n"
        "Short Row,battery\n"
        "OnlyName\n"
        ",,,\n"
    )
    parsed = parse_assets_csv(csv_text)
    assert parsed == [
        {
            "name": "Rooftop PV",
            "asset_type": "solar_pv",
            "capacity_kw": 25.5,
            "efficiency": 0.88,
        },
        {
            "name": "Short Row",
            "asset_type": "battery",
            "capacity_kw": 0.0,
            "efficiency": None,
        },
    ]


def test_parse_assets_csv_empty_returns_empty_list() -> None:
    assert parse_assets_csv("") == []
    assert parse_assets_csv("\ufeff   \n") == []
    assert parse_assets_csv("name,asset_type,capacity_kw,efficiency\n") == []


def test_parse_assets_csv_rejects_nul_bytes_and_oversized_payload() -> None:
    with pytest.raises(ValueError, match="NUL"):
        parse_assets_csv("name,asset_type,capacity_kw\nPV\x00,solar_pv,10\n")

    with pytest.raises(ValueError, match="maximum allowed length"):
        parse_assets_csv("a" * (MAX_CSV_CHARS + 1))


@pytest.mark.parametrize("bad_capacity", ["NaN", "Inf", "-Inf", "-1.5", "not-a-num"])
def test_parse_assets_csv_rejects_invalid_capacity(bad_capacity: str) -> None:
    csv_text = (
        f"name,asset_type,capacity_kw,efficiency\nPV,solar_pv,{bad_capacity},0.9\n"
    )
    with pytest.raises(ValueError, match=r"Row 2.*capacity_kw"):
        parse_assets_csv(csv_text)


@pytest.mark.parametrize("bad_eff", ["0", "0.0", "-0.2", "1.5", "NaN", "Inf", "high"])
def test_parse_assets_csv_rejects_invalid_efficiency(bad_eff: str) -> None:
    csv_text = f"name,asset_type,capacity_kw,efficiency\nBESS,battery,50,{bad_eff}\n"
    with pytest.raises(ValueError, match=r"Row 2.*efficiency"):
        parse_assets_csv(csv_text)


def test_assets_csv_round_trip() -> None:
    original: list[dict[str, object]] = [
        {
            "name": "'s-Hertogenbosch PV",
            "asset_type": "solar_pv",
            "capacity_kw": 42.5,
            "efficiency": 0.95,
        },
        {
            "name": "Office BESS",
            "asset_type": "battery",
            "capacity_kw": 100.0,
            "efficiency": None,
        },
    ]
    exported = export_assets_csv(original)
    reimported = parse_assets_csv(exported)
    assert reimported == original


# ---------------------------------------------------------------------------
# Unit tests: parse_buildings_csv
# ---------------------------------------------------------------------------


def test_parse_buildings_csv_handles_bom_headers_ragged_and_bounds() -> None:
    csv_text = (
        "\ufeff name , building_type , floor_area_m2 , construction_year \n"
        "Historic Hall,mixed,420.5,1600\n"
        "Future Lab,office,1200,2100\n"
        "Ragged Shed,warehouse\n"
        "MissingTypeOnly\n"
    )
    parsed = parse_buildings_csv(csv_text)
    assert parsed == [
        {
            "name": "Historic Hall",
            "building_type": "mixed",
            "floor_area_m2": 420.5,
            "construction_year": 1600,
        },
        {
            "name": "Future Lab",
            "building_type": "office",
            "floor_area_m2": 1200.0,
            "construction_year": 2100,
        },
        {
            "name": "Ragged Shed",
            "building_type": "warehouse",
            "floor_area_m2": 0.0,
            "construction_year": None,
        },
    ]


@pytest.mark.parametrize("bad_area", ["NaN", "Inf", "-Inf", "-10", "huge"])
def test_parse_buildings_csv_rejects_invalid_floor_area(bad_area: str) -> None:
    csv_text = f"name,building_type,floor_area_m2,construction_year\nHQ,office,{bad_area},2010\n"
    with pytest.raises(ValueError, match=r"Row 2.*floor_area_m2"):
        parse_buildings_csv(csv_text)


@pytest.mark.parametrize("bad_year", ["1599", "2101", "2020.5", "NaN", "unknown"])
def test_parse_buildings_csv_rejects_invalid_construction_year(bad_year: str) -> None:
    csv_text = (
        "name,building_type,floor_area_m2,construction_year\n"
        f"HQ,office,500,{bad_year}\n"
    )
    with pytest.raises(ValueError, match=r"Row 2.*construction_year"):
        parse_buildings_csv(csv_text)


def test_parse_buildings_csv_empty_and_nul_bytes() -> None:
    assert parse_buildings_csv("") == []
    assert parse_buildings_csv("\ufeff   \n") == []
    assert (
        parse_buildings_csv("name,building_type,floor_area_m2,construction_year\n")
        == []
    )
    with pytest.raises(ValueError, match="NUL"):
        parse_buildings_csv("name,building_type,floor_area_m2\nHQ\x00,office,100\n")


def test_buildings_csv_round_trip() -> None:
    original: list[dict[str, object]] = [
        {
            "name": "Campus North",
            "building_type": "office",
            "floor_area_m2": 1500.0,
            "construction_year": 2018,
        },
        {
            "name": "Depot",
            "building_type": "warehouse",
            "floor_area_m2": 600.0,
            "construction_year": None,
        },
    ]
    exported = export_buildings_csv(original)
    reimported = parse_buildings_csv(exported)
    assert reimported == original


# ---------------------------------------------------------------------------
# Live HTTP / DB integration tests (auth, tenant isolation, headers, payload)
# ---------------------------------------------------------------------------


async def _register_user(client: AsyncClient, email: str, name: str) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _create_environment(
    client: AsyncClient, headers: dict[str, str], name: str = "CSV Export Env"
) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": name, "environment_type": "BUILDING", "country": "NL"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def test_export_csv_endpoints_require_authentication(
    client: AsyncClient,
) -> None:
    assets_resp = await client.get("/api/v1/environments/1/export/assets.csv")
    buildings_resp = await client.get("/api/v1/environments/1/export/buildings.csv")
    assert assets_resp.status_code == 401
    assert buildings_resp.status_code == 401


async def test_export_csv_endpoints_block_cross_tenant_idor(
    client: AsyncClient,
) -> None:
    owner_headers = await _register_user(client, "owner-csv@example.com", "Owner")
    other_headers = await _register_user(client, "other-csv@example.com", "Other")
    env_id = await _create_environment(client, owner_headers)

    assets_resp = await client.get(
        f"/api/v1/environments/{env_id}/export/assets.csv",
        headers=other_headers,
    )
    buildings_resp = await client.get(
        f"/api/v1/environments/{env_id}/export/buildings.csv",
        headers=other_headers,
    )
    missing_resp = await client.get(
        "/api/v1/environments/999999/export/assets.csv",
        headers=owner_headers,
    )
    assert assets_resp.status_code == 404
    assert buildings_resp.status_code == 404
    assert missing_resp.status_code == 404


async def test_export_assets_csv_endpoint_returns_hardened_csv(
    client: AsyncClient,
) -> None:
    headers = await _register_user(client, "assets-csv@example.com", "Assets User")
    env_id = await _create_environment(client, headers)

    r1 = await client.post(
        f"/api/v1/environments/{env_id}/assets",
        json={
            "name": "=CMD|' /C calc'!A0",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 25.0,
            "efficiency": 0.9,
        },
        headers=headers,
    )
    assert r1.status_code == 201, r1.text

    r2 = await client.post(
        f"/api/v1/environments/{env_id}/assets",
        json={
            "name": "Campus Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 100.0,
            "storage_kwh": 200.0,
            "efficiency": 0.92,
        },
        headers=headers,
    )
    assert r2.status_code == 201, r2.text

    resp = await client.get(
        f"/api/v1/environments/{env_id}/export/assets.csv",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"
    assert (
        resp.headers["content-disposition"]
        == f'attachment; filename="environment-{env_id}-assets.csv"'
    )

    rows = list(csv.DictReader(StringIO(resp.text)))
    assert rows == [
        {
            "name": "'=CMD|' /C calc'!A0",
            "asset_type": "solar_pv",
            "capacity_kw": "25.0",
            "efficiency": "0.9",
        },
        {
            "name": "Campus Battery",
            "asset_type": "battery",
            "capacity_kw": "100.0",
            "efficiency": "0.92",
        },
    ]


async def test_export_buildings_csv_endpoint_returns_hardened_csv(
    client: AsyncClient,
) -> None:
    headers = await _register_user(
        client, "buildings-csv@example.com", "Buildings User"
    )
    env_id = await _create_environment(client, headers)

    r1 = await client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "@SUM(1+1)",
            "building_type": "OFFICE",
            "floor_area_m2": 850.5,
            "construction_year": 2015,
        },
        headers=headers,
    )
    assert r1.status_code == 201, r1.text

    r2 = await client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": "Student Housing",
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 400.0,
        },
        headers=headers,
    )
    assert r2.status_code == 201, r2.text

    resp = await client.get(
        f"/api/v1/environments/{env_id}/export/buildings.csv",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"
    assert (
        resp.headers["content-disposition"]
        == f'attachment; filename="environment-{env_id}-buildings.csv"'
    )

    rows = list(csv.DictReader(StringIO(resp.text)))
    assert rows == [
        {
            "name": "'@SUM(1+1)",
            "building_type": "office",
            "floor_area_m2": "850.5",
            "construction_year": "2015",
        },
        {
            "name": "Student Housing",
            "building_type": "residential",
            "floor_area_m2": "400.0",
            "construction_year": "",
        },
    ]
