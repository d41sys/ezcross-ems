"""Open-Meteo weather crawler — mocked HTTP, no live network."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import httpx
import pytest

from app.services.weather import open_meteo
from app.services.weather.open_meteo import (
    OpenMeteoError,
    fetch_weather_covariates,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    open_meteo._CACHE.clear()


def _archive_payload() -> dict[str, Any]:
    return {
        "hourly": {
            "time": ["2026-01-01T00:00", "2026-01-01T01:00", "2026-01-01T02:00"],
            "temperature_2m": [4.0, 3.5, 3.0],
            "shortwave_radiation": [0.0, 0.0, 10.0],
        }
    }


def test_fetch_past_covariates_uses_archive_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
        captured["url"] = url
        captured["params"] = params
        return _FakeResponse(_archive_payload())

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)

    series = fetch_weather_covariates(
        latitude=52.0,
        longitude=5.0,
        start=date(2026, 1, 1),
        end=date(2026, 1, 1),
        roles=["temperature", "irradiance"],
        future=False,
    )

    assert "archive" in captured["url"]
    assert captured["params"]["start_date"] == "2026-01-01"
    assert series["temperature"].variable == "temperature_2m"
    assert series["temperature"].values == [4.0, 3.5, 3.0]
    assert series["irradiance"].values == [0.0, 0.0, 10.0]


def test_fetch_future_covariates_uses_forecast_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
        captured["url"] = url
        captured["params"] = params
        return _FakeResponse(_archive_payload())

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)

    fetch_weather_covariates(
        latitude=52.0,
        longitude=5.0,
        start=date(2026, 1, 1),
        end=date(2026, 1, 7),
        roles=["temperature"],
        future=True,
        forecast_days=7,
    )

    assert "forecast" in captured["url"]
    assert captured["params"]["forecast_days"] == 7


def test_unknown_role_raises() -> None:
    with pytest.raises(OpenMeteoError, match="Unsupported weather role"):
        fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=date(2026, 1, 1),
            end=date(2026, 1, 1),
            roles=["unobtanium"],
        )


def test_network_failure_raises_openmeteo_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)

    with pytest.raises(OpenMeteoError, match="request failed"):
        fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=date(2026, 1, 1),
            end=date(2026, 1, 1),
            roles=["temperature"],
        )


def test_second_call_is_served_from_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
        calls["n"] += 1
        return _FakeResponse(_archive_payload())

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)

    kwargs = {
        "latitude": 52.0,
        "longitude": 5.0,
        "start": date(2026, 1, 1),
        "end": date(2026, 1, 1),
        "roles": ["temperature"],
    }
    first = fetch_weather_covariates(**kwargs)
    second = fetch_weather_covariates(**kwargs)
    assert calls["n"] == 1  # cached on the second call
    assert first["temperature"].values == second["temperature"].values


def test_forecast_model_is_requested_and_cached_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
        calls.append(dict(params))
        return _FakeResponse(_archive_payload())

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)

    kwargs: dict[str, Any] = dict(
        latitude=52.0,
        longitude=5.0,
        start=date(2026, 1, 1),
        end=date(2026, 1, 2),
        roles=["temperature"],
        future=True,
        forecast_days=1,
    )
    fetch_weather_covariates(**kwargs, model="knmi_seamless")
    fetch_weather_covariates(**kwargs, model="icon_seamless")
    fetch_weather_covariates(**kwargs)

    # Each model is its own request (a cached KNMI answer must not be served for ICON).
    assert [call.get("models") for call in calls] == [
        "knmi_seamless",
        "icon_seamless",
        None,
    ]


def test_an_hour_without_a_value_is_left_out_and_asked_for_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = _archive_payload()
    missing["hourly"]["temperature_2m"] = [4.0, None, 3.0]
    answers = [missing, _archive_payload()]
    monkeypatch.setattr(
        open_meteo.httpx, "get", lambda *_, **__: _FakeResponse(answers.pop(0))
    )

    def temperature() -> dict[str, float]:
        day = date(2026, 1, 1)
        item = fetch_weather_covariates(
            latitude=52.0, longitude=5.0, start=day, end=day, roles=["temperature"]
        )["temperature"]
        return dict(zip(item.timestamps, item.values, strict=True))

    assert temperature() == {"2026-01-01T00:00": 4.0, "2026-01-01T02:00": 3.0}
    assert temperature()["2026-01-01T01:00"] == 3.5


def test_the_forecast_of_yesterday_is_not_used_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake_get(*_: Any, **__: Any) -> _FakeResponse:
        nonlocal calls
        calls += 1
        return _FakeResponse(_archive_payload())

    class _Clock(datetime):
        day = 1

        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 1, cls.day, 23, tzinfo=tz)

    monkeypatch.setattr(open_meteo.httpx, "get", fake_get)
    monkeypatch.setattr(open_meteo, "datetime", _Clock)

    def fetch() -> None:
        day = date(2026, 1, 1)
        fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=day,
            end=day,
            roles=["temperature"],
            future=True,
        )

    fetch()
    fetch()
    assert calls == 1
    _Clock.day = 2
    fetch()
    assert calls == 2
