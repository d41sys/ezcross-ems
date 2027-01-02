"""API integration tests for day-ahead market price endpoints and tariff dataset import."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

from app.services import library_service
from app.services.market_prices import day_ahead_feed


class _FakeProviderResponse:
    def __init__(self, payload: dict[str, Any], *, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://api.energy-charts.info/price")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )

    def json(self) -> dict[str, Any]:
        return self._payload


def _epoch(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 5, 1, hour, minute, tzinfo=UTC).timestamp())


def _sample_15min_payload(hour: int = 0) -> dict[str, Any]:
    return {
        "unix_seconds": [
            _epoch(hour, 0),
            _epoch(hour, 15),
            _epoch(hour, 30),
            _epoch(hour, 45),
            _epoch(hour + 1, 0),
            _epoch(hour + 1, 15),
            _epoch(hour + 1, 30),
            _epoch(hour + 1, 45),
        ],
        "price": [90.0, 95.0, 105.0, 110.0, -5.0, 5.0, 15.0, 25.0],
        "unit": "EUR / MWh",
    }


@pytest.fixture(autouse=True)
def _clear_price_cache() -> None:
    day_ahead_feed.clear_cache()


@pytest.mark.asyncio
async def test_market_prices_endpoints_require_authentication(
    client: AsyncClient,
) -> None:
    r_zones = await client.get("/api/v1/market-prices/zones")
    assert r_zones.status_code == 401

    r_prices = await client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
        },
    )
    assert r_prices.status_code == 401

    r_save = await client.post(
        "/api/v1/market-prices/day-ahead/save-dataset",
        json={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
        },
    )
    assert r_save.status_code == 401


@pytest.mark.asyncio
async def test_list_bidding_zones_returns_supported_zones(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.get("/api/v1/market-prices/zones")
    assert resp.status_code == 200
    zones = resp.json()
    codes = {z["code"] for z in zones}
    assert codes == {"NL", "BE", "SE1", "SE2", "SE3", "SE4", "DE-LU"}
    nl = next(z for z in zones if z["code"] == "NL")
    assert nl["eic"] == "10YNL----------L"
    assert nl["currency"] == "EUR"


@pytest.mark.asyncio
async def test_get_day_ahead_prices_caches_and_aggregates(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def fake_get(
        url: str, params: dict[str, str], timeout: float
    ) -> _FakeProviderResponse:
        calls["n"] += 1
        # Only an answer that reaches the end of the day is kept.
        return _FakeProviderResponse(_sample_15min_payload(hour=20))

    monkeypatch.setattr(day_ahead_feed.httpx, "get", fake_get)

    r1 = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
            "resolution_minutes": 15,
        },
    )
    assert r1.status_code == 200, r1.text
    body1 = r1.json()
    assert body1["zone"] == "NL"
    assert body1["resolution_minutes"] == 15
    assert body1["native_resolution_minutes"] == 15
    assert body1["cached"] is False
    assert body1["summary"]["step_count"] == 8
    assert body1["summary"]["negative_price_steps"] == 1
    assert len(body1["points"]) == 8
    assert body1["points"][0]["price_eur_kwh"] == pytest.approx(0.09)

    r2 = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
            "resolution_minutes": 60,
        },
    )
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["cached"] is True
    assert body2["resolution_minutes"] == 60
    assert body2["native_resolution_minutes"] == 15
    assert body2["summary"]["step_count"] == 2
    assert body2["points"][0]["price_eur_mwh"] == pytest.approx(100.0)
    assert body2["points"][1]["price_eur_mwh"] == pytest.approx(10.0)
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_get_day_ahead_prices_validation_and_upstream_errors(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r_bad_zone = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "ZZ",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
        },
    )
    assert r_bad_zone.status_code == 422

    r_bad_range = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-05",
            "end_date": "2026-05-01",
        },
    )
    assert r_bad_range.status_code == 422

    r_bad_res = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
            "resolution_minutes": 30,
        },
    )
    assert r_bad_res.status_code == 422

    def boom(url: str, params: dict[str, str], timeout: float) -> _FakeProviderResponse:
        raise httpx.ConnectError("provider unreachable")

    monkeypatch.setattr(day_ahead_feed.httpx, "get", boom)

    r_upstream = await auth_client.get(
        "/api/v1/market-prices/day-ahead",
        params={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
        },
    )
    assert r_upstream.status_code == 502
    assert "request failed" in r_upstream.json()["detail"]


@pytest.mark.asyncio
async def test_save_day_ahead_as_tariff_dataset_persists_csv_and_metadata(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(
        day_ahead_feed.httpx,
        "get",
        lambda url, params, timeout: _FakeProviderResponse(_sample_15min_payload()),
    )

    resp = await auth_client.post(
        "/api/v1/market-prices/day-ahead/save-dataset",
        json={
            "zone": "NL",
            "start_date": "2026-05-01",
            "end_date": "2026-05-01",
            "resolution_minutes": 60,
            "name": "NL EPEX May 1",
        },
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert payload["zone"] == "NL"
    assert payload["resolution_minutes"] == 60
    assert payload["native_resolution_minutes"] == 15
    assert payload["step_count"] == 2

    dataset = payload["dataset"]
    assert dataset["name"] == "NL EPEX May 1"
    assert dataset["category"] == "TARIFF"
    assert dataset["file_type"] == "CSV"
    assert dataset["row_count"] == 2
    assert dataset["metadata_"]["zone"] == "NL"
    assert dataset["metadata_"]["resolution_minutes"] == 60
    assert dataset["metadata_"]["date_range"] == {
        "start": "2026-05-01",
        "end": "2026-05-01",
    }
    assert "Energy-Charts" in dataset["metadata_"]["source"]

    preview_resp = await auth_client.get(f"/api/v1/datasets/{dataset['id']}/preview")
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["columns"] == ["timestamp", "import_price_eur_kwh", "price_eur_mwh"]
    assert len(preview["rows"]) == 2
    assert preview["rows"][0]["timestamp"] == "2026-05-01T00:00:00Z"
    assert float(preview["rows"][0]["price_eur_mwh"]) == pytest.approx(100.0)
    assert float(preview["rows"][0]["import_price_eur_kwh"]) == pytest.approx(0.1)
