"""Unit tests for the day-ahead electricity price feed adapter — mocked HTTP, no DB."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from app.services.market_prices import day_ahead_feed
from app.services.market_prices.day_ahead_feed import (
    BIDDING_ZONES,
    DayAheadPriceError,
    DayAheadPriceValidationError,
    clear_cache,
    fetch_day_ahead_prices,
)


class _FakeResponse:
    def __init__(
        self,
        payload: Any,
        *,
        status_code: int = 200,
        json_error: Exception | None = None,
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://api.energy-charts.info/price")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=response,
            )

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    clear_cache()


def _epoch(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 5, 1, hour, minute, tzinfo=UTC).timestamp())


def _native_15min_payload() -> dict[str, Any]:
    # Two hours of 15-minute data (8 intervals), including negative prices in hour 1.
    timestamps = [
        _epoch(0, 0),
        _epoch(0, 15),
        _epoch(0, 30),
        _epoch(0, 45),
        _epoch(1, 0),
        _epoch(1, 15),
        _epoch(1, 30),
        _epoch(1, 45),
    ]
    prices = [80.0, 100.0, 120.0, 100.0, -20.0, -10.0, 10.0, 20.0]
    return {"unix_seconds": timestamps, "price": prices, "unit": "EUR / MWh"}


def _day_payload(quarters: int = 96) -> dict[str, Any]:
    timestamps = [_epoch(0) + 900 * i for i in range(quarters)]
    return {"unix_seconds": timestamps, "price": [80.0] * quarters, "unit": "EUR / MWh"}


def _native_60min_payload() -> dict[str, Any]:
    timestamps = [_epoch(0, 0), _epoch(1, 0), _epoch(2, 0)]
    prices = [50.0, -15.0, 125.0]
    return {"unix_seconds": timestamps, "price": prices, "unit": "EUR / MWh"}


def test_supported_bidding_zones_catalog() -> None:
    assert set(BIDDING_ZONES.keys()) == {
        "NL",
        "BE",
        "SE1",
        "SE2",
        "SE3",
        "SE4",
        "DE-LU",
    }
    assert BIDDING_ZONES["NL"].eic == "10YNL----------L"
    assert BIDDING_ZONES["BE"].eic == "10YBE----------2"
    assert BIDDING_ZONES["SE1"].eic == "10Y1001A1001A44P"
    assert BIDDING_ZONES["SE4"].eic == "10Y1001A1001A47J"
    assert BIDDING_ZONES["DE-LU"].eic == "10Y1001A1001A82H"
    assert all(z.currency == "EUR" for z in BIDDING_ZONES.values())


def test_fetch_native_15min_prices_and_summary_stats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        captured["url"] = url
        captured["params"] = params
        captured["timeout"] = timeout
        return _FakeResponse(_native_15min_payload())

    monkeypatch.setattr(day_ahead_feed.httpx, "get", fake_get)

    series = fetch_day_ahead_prices(
        zone="nl",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )

    assert captured["params"] == {
        "bzn": "NL",
        "start": "2026-05-01",
        "end": "2026-05-01",
    }
    assert series.zone == "NL"
    assert series.country == "NL"
    assert series.currency == "EUR"
    assert series.resolution_minutes == 15
    assert series.native_resolution_minutes == 15
    assert series.cached is False
    assert series.step_count == 8
    assert series.timestamps[0] == "2026-05-01T00:00:00Z"
    assert series.timestamps[1] == "2026-05-01T00:15:00Z"
    assert series.prices_eur_mwh == [
        80.0,
        100.0,
        120.0,
        100.0,
        -20.0,
        -10.0,
        10.0,
        20.0,
    ]
    assert series.prices_eur_kwh == [
        pytest.approx(p / 1000.0) for p in series.prices_eur_mwh
    ]
    assert series.mean_eur_mwh == pytest.approx(50.0)
    assert series.min_eur_mwh == pytest.approx(-20.0)
    assert series.max_eur_mwh == pytest.approx(120.0)
    assert series.peak_spread_eur_mwh == pytest.approx(140.0)
    assert series.negative_price_steps == 2


def test_aggregate_15min_native_to_60min_arithmetic_mean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        return _FakeResponse(_native_15min_payload())

    monkeypatch.setattr(day_ahead_feed.httpx, "get", fake_get)

    series = fetch_day_ahead_prices(
        zone="DE-LU",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=60,
    )

    assert series.resolution_minutes == 60
    assert series.native_resolution_minutes == 15
    assert series.step_count == 2
    assert series.timestamps == ["2026-05-01T00:00:00Z", "2026-05-01T01:00:00Z"]
    # Hour 0 mean: (80+100+120+100)/4 = 100.0; Hour 1 mean: (-20-10+10+20)/4 = 0.0
    assert series.prices_eur_mwh == [pytest.approx(100.0), pytest.approx(0.0)]
    assert series.prices_eur_kwh == [pytest.approx(0.1), pytest.approx(0.0)]
    assert series.negative_price_steps == 0


def test_expand_60min_native_to_15min_preserves_native_resolution_annotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        return _FakeResponse(_native_60min_payload())

    monkeypatch.setattr(day_ahead_feed.httpx, "get", fake_get)

    series = fetch_day_ahead_prices(
        zone="SE3",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )

    assert series.zone == "SE3"
    assert series.country == "SE"
    assert series.resolution_minutes == 15
    assert series.native_resolution_minutes == 60
    assert series.step_count == 12
    assert series.timestamps[:4] == [
        "2026-05-01T00:00:00Z",
        "2026-05-01T00:15:00Z",
        "2026-05-01T00:30:00Z",
        "2026-05-01T00:45:00Z",
    ]
    assert series.prices_eur_mwh == [50.0] * 4 + [-15.0] * 4 + [125.0] * 4
    assert series.negative_price_steps == 4


def test_a_day_that_is_not_published_yet_is_asked_for_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = [_day_payload(40), _day_payload(), _day_payload()]
    monkeypatch.setattr(
        day_ahead_feed.httpx, "get", lambda *_, **__: _FakeResponse(answers.pop(0))
    )
    day = date(2026, 5, 1)
    counts = [
        fetch_day_ahead_prices(zone="NL", start_date=day, end_date=day).step_count
        for _ in range(3)
    ]
    assert counts == [40, 96, 96]
    assert len(answers) == 1


def test_lru_cache_hit_miss_eviction_and_resolution_reuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def fake_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        calls["n"] += 1
        return _FakeResponse(_day_payload())

    monkeypatch.setattr(day_ahead_feed.httpx, "get", fake_get)
    monkeypatch.setattr(day_ahead_feed, "MAX_CACHE_ENTRIES", 2)

    # First call hits network.
    s1 = fetch_day_ahead_prices(
        zone="NL",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )
    assert s1.cached is False
    assert calls["n"] == 1

    # Same window at 60-min reuses raw cached response without another HTTP call.
    s2 = fetch_day_ahead_prices(
        zone="NL",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=60,
    )
    assert s2.cached is True
    assert s2.step_count == 24
    assert calls["n"] == 1

    # Mutating returned lists must not corrupt cached entries.
    s2.prices_eur_mwh.append(999.0)
    s2_again = fetch_day_ahead_prices(
        zone="NL",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=60,
    )
    assert s2_again.step_count == 24

    # Insert BE and SE1 to evict NL (bounded LRU size = 2).
    fetch_day_ahead_prices(
        zone="BE",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )
    fetch_day_ahead_prices(
        zone="SE1",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )
    assert calls["n"] == 3

    # NL was evicted, so fetching NL again misses cache.
    s_nl_reloaded = fetch_day_ahead_prices(
        zone="NL",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=15,
    )
    assert s_nl_reloaded.cached is False
    assert calls["n"] == 4


def test_retries_transient_5xx_and_raises_on_persistent_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = {"n": 0}

    def flaky_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        attempts["n"] += 1
        if attempts["n"] < 2:
            return _FakeResponse({}, status_code=503)
        return _FakeResponse(_native_60min_payload())

    monkeypatch.setattr(day_ahead_feed.httpx, "get", flaky_get)

    series = fetch_day_ahead_prices(
        zone="NL",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=60,
    )
    assert attempts["n"] == 2
    assert series.step_count == 3

    clear_cache()

    def failing_get(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        raise httpx.ConnectError("upstream down")

    monkeypatch.setattr(day_ahead_feed.httpx, "get", failing_get)

    with pytest.raises(DayAheadPriceError, match="request failed"):
        fetch_day_ahead_prices(
            zone="NL",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 1),
            resolution_minutes=60,
        )


def test_non_retryable_4xx_fails_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def bad_request(url: str, params: dict[str, str], timeout: float) -> _FakeResponse:
        calls["n"] += 1
        return _FakeResponse({}, status_code=400)

    monkeypatch.setattr(day_ahead_feed.httpx, "get", bad_request)

    with pytest.raises(DayAheadPriceError, match="HTTP 400"):
        fetch_day_ahead_prices(
            zone="NL",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 1),
            resolution_minutes=60,
        )
    assert calls["n"] == 1


@pytest.mark.parametrize(
    "bad_payload,match",
    [
        ({"unix_seconds": [], "price": []}, "no data"),
        ({"unix_seconds": [_epoch(0)], "price": [10.0, 20.0]}, "does not match"),
        ({"unix_seconds": [_epoch(0)], "price": [float("nan")]}, "non-finite"),
        ({"unix_seconds": [_epoch(0)], "price": ["bad"]}, "invalid numeric"),
        ({"unix_seconds": [_epoch(0)], "price": [None]}, "empty/null"),
        ({"unix_seconds": [_epoch(0), _epoch(0)], "price": [10.0, 12.0]}, "duplicate"),
    ],
)
def test_malformed_provider_payloads_raise_error(
    monkeypatch: pytest.MonkeyPatch,
    bad_payload: dict[str, Any],
    match: str,
) -> None:
    monkeypatch.setattr(
        day_ahead_feed.httpx,
        "get",
        lambda url, params, timeout: _FakeResponse(bad_payload),
    )

    with pytest.raises(DayAheadPriceError, match=match):
        fetch_day_ahead_prices(
            zone="NL",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 1),
            resolution_minutes=60,
        )


def test_trailing_null_price_slots_are_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "unix_seconds": [_epoch(0), _epoch(1), _epoch(2)],
        "price": [40.0, 60.0, None],
    }
    monkeypatch.setattr(
        day_ahead_feed.httpx,
        "get",
        lambda url, params, timeout: _FakeResponse(payload),
    )

    series = fetch_day_ahead_prices(
        zone="BE",
        start_date=date(2026, 5, 1),
        end_date=date(2026, 5, 1),
        resolution_minutes=60,
    )
    assert series.step_count == 2
    assert series.prices_eur_mwh == [40.0, 60.0]


@pytest.mark.parametrize(
    "kwargs,match",
    [
        (
            {
                "zone": "XX",
                "start_date": date(2026, 5, 1),
                "end_date": date(2026, 5, 1),
            },
            "Unsupported bidding zone",
        ),
        (
            {
                "zone": "   ",
                "start_date": date(2026, 5, 1),
                "end_date": date(2026, 5, 1),
            },
            "Invalid bidding zone",
        ),
        (
            {
                "zone": "NL",
                "start_date": date(2026, 5, 5),
                "end_date": date(2026, 5, 1),
            },
            "must not be after",
        ),
        (
            {
                "zone": "NL",
                "start_date": date(2025, 1, 1),
                "end_date": date(2026, 5, 1),
            },
            "maximum supported span",
        ),
        (
            {
                "zone": "NL",
                "start_date": date(2026, 5, 1),
                "end_date": date(2026, 5, 1),
                "resolution_minutes": 30,
            },
            "Invalid resolution_minutes",
        ),
        (
            {
                "zone": "NL",
                "start_date": date(2026, 5, 1),
                "end_date": date(2026, 5, 1),
                "resolution_minutes": True,
            },
            "Invalid resolution_minutes",
        ),
        (
            {
                "zone": "NL",
                "start_date": "not-a-date",
                "end_date": date(2026, 5, 1),
            },
            "Invalid start_date",
        ),
    ],
)
def test_validation_errors(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(DayAheadPriceValidationError, match=match):
        fetch_day_ahead_prices(**kwargs)
