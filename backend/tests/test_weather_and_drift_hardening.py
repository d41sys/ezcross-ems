"""Hardening regression tests for Open-Meteo weather crawler & forecast drift monitoring."""

from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime
from typing import Any

import httpx
import pytest

from app.services.monitoring.forecast_drift import (
    _is_finite_number,
    _mae,
    accuracy_trend,
    compute_drift_report,
    drift_verdict,
    population_stability_index,
)
from app.services.weather import open_meteo
from app.services.weather.open_meteo import (
    MAX_CACHE_ENTRIES,
    OpenMeteoError,
    clear_cache,
    fetch_weather_covariates,
)


class _FakeResponse:
    def __init__(
        self,
        payload: Any = None,
        *,
        status_code: int = 200,
        json_error: Exception | None = None,
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://api.open-meteo.com/v1/forecast")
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


_UNSET = object()


def _valid_payload(
    *,
    temps: Any = _UNSET,
    irradiance: Any = _UNSET,
    times: Any = _UNSET,
) -> dict[str, Any]:
    return {
        "hourly": {
            "time": (
                ["2026-01-01T00:00", "2026-01-01T01:00", "2026-01-01T02:00"]
                if times is _UNSET
                else times
            ),
            "temperature_2m": [4.0, 3.5, 3.0] if temps is _UNSET else temps,
            "shortwave_radiation": [0.0, 10.0, 20.0]
            if irradiance is _UNSET
            else irradiance,
        }
    }


@pytest.fixture(autouse=True)
def _reset_weather_cache() -> None:
    clear_cache()


# ---------------------------------------------------------------------------
# Open-Meteo input validation
# ---------------------------------------------------------------------------


class TestOpenMeteoInputValidation:
    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [
            (-90.0001, 5.0),
            (90.0001, 5.0),
            (-91.0, 5.0),
            (91.0, 5.0),
            (52.0, -180.0001),
            (52.0, 180.0001),
            (52.0, -181.0),
            (52.0, 181.0),
            (float("nan"), 5.0),
            (float("inf"), 5.0),
            (float("-inf"), 5.0),
            (52.0, float("nan")),
            (52.0, float("inf")),
            (52.0, float("-inf")),
            (True, 5.0),
            (False, 5.0),
            (52.0, True),
            (52.0, False),
        ],
    )
    def test_invalid_coordinates_fail_fast_without_http(
        self,
        monkeypatch: pytest.MonkeyPatch,
        latitude: Any,
        longitude: Any,
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError):
            fetch_weather_covariates(
                latitude=latitude,
                longitude=longitude,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 0

    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [(-90.0, -180.0), (0.0, 0.0), (90.0, 180.0)],
    )
    def test_boundary_coordinates_are_accepted(
        self,
        monkeypatch: pytest.MonkeyPatch,
        latitude: float,
        longitude: float,
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload()),
        )
        result = fetch_weather_covariates(
            latitude=latitude,
            longitude=longitude,
            start=date(2026, 1, 1),
            end=date(2026, 1, 1),
            roles=["temperature"],
        )
        assert result["temperature"].values == [4.0, 3.5, 3.0]

    def test_start_after_end_rejected_for_archive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="start date"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 5),
                end=date(2026, 1, 4),
                roles=["temperature"],
                future=False,
            )
        with pytest.raises(OpenMeteoError, match="start date"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=datetime(2026, 1, 5, 0, 0),
                end=datetime(2026, 1, 4, 23, 59),
                roles=["temperature"],
                future=False,
            )
        assert calls == 0

    def test_same_calendar_day_datetimes_accepted_for_archive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload()),
        )
        result = fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=datetime(2026, 1, 5, 18, 0),
            end=datetime(2026, 1, 5, 6, 0),
            roles=["temperature"],
            future=False,
        )
        assert len(result["temperature"].values) == 3

    def test_non_date_start_or_end_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)
        with pytest.raises(OpenMeteoError, match="expected date or datetime"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start="2026-01-01",  # type: ignore[arg-type]
                end=date(2026, 1, 2),
                roles=["temperature"],
            )
        assert calls == 0

    @pytest.mark.parametrize("bad_days", [0, -1, 17, 30, True, False, 3.5, "7"])
    def test_invalid_forecast_days_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        bad_days: Any,
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="forecast_days"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 2),
                roles=["temperature"],
                future=True,
                forecast_days=bad_days,
            )
        assert calls == 0

    @pytest.mark.parametrize("forecast_days", [1, 16])
    def test_valid_boundary_forecast_days_accepted(
        self, monkeypatch: pytest.MonkeyPatch, forecast_days: int
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload()),
        )
        series = fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=date(2026, 1, 1),
            end=date(2026, 1, 2),
            roles=["temperature"],
            future=True,
            forecast_days=forecast_days,
        )
        assert series["temperature"].values == [4.0, 3.5, 3.0]

    @pytest.mark.parametrize("bad_roles", [[], (), "temperature", ["bogus"]])
    def test_invalid_or_empty_roles_rejected(
        self, monkeypatch: pytest.MonkeyPatch, bad_roles: Any
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=bad_roles,
            )
        assert calls == 0


# ---------------------------------------------------------------------------
# Open-Meteo LRU cache & defensive copies
# ---------------------------------------------------------------------------


class TestOpenMeteoCache:
    def test_cache_is_bounded_ordered_dict(self) -> None:
        assert isinstance(open_meteo._CACHE, OrderedDict)
        assert MAX_CACHE_ENTRIES == 256

    def test_lru_eviction_preserves_recently_used_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(open_meteo, "MAX_CACHE_ENTRIES", 3)
        calls: list[float] = []

        def fake_get(url: str, params: dict[str, Any], timeout: float) -> _FakeResponse:
            calls.append(float(params["latitude"]))
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        def fetch_lat(lat: float) -> None:
            fetch_weather_covariates(
                latitude=lat,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )

        # Fill cache to capacity: [10.0, 20.0, 30.0]
        fetch_lat(10.0)
        fetch_lat(20.0)
        fetch_lat(30.0)
        assert len(open_meteo._CACHE) == 3

        # Touch 10.0 so 20.0 becomes the LRU entry
        fetch_lat(10.0)
        assert calls == [10.0, 20.0, 30.0]

        # Insert 40.0 -> evicts 20.0 (LRU), keeps 10.0, 30.0, 40.0
        fetch_lat(40.0)
        assert len(open_meteo._CACHE) == 3
        assert calls == [10.0, 20.0, 30.0, 40.0]

        # 10.0 is still a cache hit; 20.0 was evicted and triggers a new request
        fetch_lat(10.0)
        assert calls == [10.0, 20.0, 30.0, 40.0]
        fetch_lat(20.0)
        assert calls == [10.0, 20.0, 30.0, 40.0, 20.0]

    def test_cache_never_exceeds_default_max_entries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload()),
        )
        for i in range(MAX_CACHE_ENTRIES + 20):
            fetch_weather_covariates(
                latitude=float(i % 90),
                longitude=float((i // 90) * 10 + (i % 10) * 0.1),
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == MAX_CACHE_ENTRIES

    def test_cache_returns_defensive_copies_preventing_mutation_corruption(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        kwargs: dict[str, Any] = {
            "latitude": 52.0,
            "longitude": 5.0,
            "start": date(2026, 1, 1),
            "end": date(2026, 1, 1),
            "roles": ["temperature", "irradiance"],
        }
        first = fetch_weather_covariates(**kwargs)
        # Mutate returned lists aggressively
        first["temperature"].values[0] = -999.0
        first["temperature"].values.append(1234.0)
        first["temperature"].timestamps.append("corrupt")

        # Separate role in same call must not share timestamps list
        assert len(first["irradiance"].timestamps) == 3

        second = fetch_weather_covariates(**kwargs)
        assert calls == 1
        assert second["temperature"].values == [4.0, 3.5, 3.0]
        assert second["temperature"].timestamps == [
            "2026-01-01T00:00",
            "2026-01-01T01:00",
            "2026-01-01T02:00",
        ]

        # Mutate cached hit result too
        second["temperature"].values.clear()
        third = fetch_weather_covariates(**kwargs)
        assert calls == 1
        assert third["temperature"].values == [4.0, 3.5, 3.0]

    def test_clear_cache_forces_refetch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)
        kwargs: dict[str, Any] = {
            "latitude": 52.0,
            "longitude": 5.0,
            "start": date(2026, 1, 1),
            "end": date(2026, 1, 1),
            "roles": ["temperature"],
        }
        fetch_weather_covariates(**kwargs)
        clear_cache()
        assert len(open_meteo._CACHE) == 0
        fetch_weather_covariates(**kwargs)
        assert calls == 2


# ---------------------------------------------------------------------------
# Open-Meteo retry policy
# ---------------------------------------------------------------------------


class TestOpenMeteoRetryPolicy:
    @pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
    def test_non_transient_4xx_fails_fast_without_retries(
        self, monkeypatch: pytest.MonkeyPatch, status_code: int
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(status_code=status_code)

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match=f"HTTP {status_code}"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 1

    @pytest.mark.parametrize("status_code", [429, 500, 502, 503, 504])
    def test_transient_429_and_5xx_retry_three_times(
        self, monkeypatch: pytest.MonkeyPatch, status_code: int
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(status_code=status_code)

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="request failed"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 3

    def test_transport_timeout_retries_and_can_recover(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise httpx.ReadTimeout("timed out")
            return _FakeResponse(_valid_payload())

        monkeypatch.setattr(httpx, "get", fake_get)

        series = fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=date(2026, 1, 1),
            end=date(2026, 1, 1),
            roles=["temperature"],
        )
        assert calls == 3
        assert series["temperature"].values == [4.0, 3.5, 3.0]

    def test_non_transport_http_error_fails_fast(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            raise httpx.TooManyRedirects("too many redirects")

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="request failed"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 1

    def test_invalid_json_fails_fast_without_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(json_error=ValueError("invalid json"))

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="invalid JSON"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 1

    @pytest.mark.parametrize("payload", [[1, 2, 3], "plain-text", 42, None])
    def test_non_object_json_fails_fast_without_retries(
        self, monkeypatch: pytest.MonkeyPatch, payload: Any
    ) -> None:
        calls = 0

        def fake_get(*args: Any, **kwargs: Any) -> _FakeResponse:
            nonlocal calls
            calls += 1
            return _FakeResponse(payload)

        monkeypatch.setattr(httpx, "get", fake_get)

        with pytest.raises(OpenMeteoError, match="non-object payload"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert calls == 1


# ---------------------------------------------------------------------------
# Open-Meteo strict hourly payload parsing
# ---------------------------------------------------------------------------


class TestOpenMeteoParseHourly:
    @pytest.mark.parametrize(
        "payload",
        [{}, {"hourly": None}, {"hourly": "not-a-dict"}, {"hourly": {}}],
    )
    def test_missing_or_non_dict_hourly_raises(
        self, monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(payload),
        )
        with pytest.raises(OpenMeteoError, match="missing 'hourly'"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == 0

    def test_missing_or_non_list_variable_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(
                {"hourly": {"time": ["2026-01-01T00:00"], "temperature_2m": "bad"}}
            ),
        )
        with pytest.raises(OpenMeteoError, match="missing variable"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == 0

    @pytest.mark.parametrize(
        "bad_time",
        [
            None,
            "2026-01-01T00:00",
            {"0": "2026-01-01"},
            123,
            ["2026-01-01", None],
            [""],
        ],
    )
    def test_invalid_hourly_time_raises(
        self, monkeypatch: pytest.MonkeyPatch, bad_time: Any
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload(times=bad_time)),
        )
        with pytest.raises(OpenMeteoError, match="hourly.time"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == 0

    @pytest.mark.parametrize("temps", [[4.0, 3.5], [4.0, 3.5, 3.0, 2.5], []])
    def test_length_mismatch_raises(
        self, monkeypatch: pytest.MonkeyPatch, temps: list[float]
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(_valid_payload(temps=temps)),
        )
        with pytest.raises(OpenMeteoError, match="length"):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == 0

    @pytest.mark.parametrize(
        "bad_value",
        [float("nan"), float("inf"), float("-inf"), True, False, "N/A", "3.5", {}],
    )
    def test_malformed_or_non_finite_values_raise(
        self, monkeypatch: pytest.MonkeyPatch, bad_value: Any
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(
                _valid_payload(temps=[4.0, bad_value, 3.0])
            ),
        )
        with pytest.raises(OpenMeteoError):
            fetch_weather_covariates(
                latitude=52.0,
                longitude=5.0,
                start=date(2026, 1, 1),
                end=date(2026, 1, 1),
                roles=["temperature"],
            )
        assert len(open_meteo._CACHE) == 0

    def test_an_hour_without_a_value_is_left_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            httpx,
            "get",
            lambda *args, **kwargs: _FakeResponse(
                _valid_payload(temps=[4.0, None, 3.0])
            ),
        )
        series = fetch_weather_covariates(
            latitude=52.0,
            longitude=5.0,
            start=date(2026, 1, 1),
            end=date(2026, 1, 1),
            roles=["temperature"],
        )
        assert series["temperature"].values == [4.0, 3.0]


# ---------------------------------------------------------------------------
# forecast_drift.py hardening
# ---------------------------------------------------------------------------


class TestForecastDriftHardening:
    @pytest.mark.parametrize("value", [0, 1, -5, 0.0, 3.14, -1e12])
    def test_is_finite_number_accepts_valid_numbers(self, value: object) -> None:
        assert _is_finite_number(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            10**400,
            -(10**400),
            None,
            "1.0",
            [],
        ],
    )
    def test_is_finite_number_rejects_invalid_values(self, value: object) -> None:
        assert _is_finite_number(value) is False

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, 10**400, -(10**400)],
    )
    def test_mae_rejects_non_finite_and_bool(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            _mae([1.0, bad_val], [1.0, 1.0])
        with pytest.raises(ValueError):
            _mae([1.0, 1.0], [1.0, bad_val])

    def test_mae_fsum_precision(self) -> None:
        actual = [0.1] * 1000
        forecasted = [0.2] * 1000
        assert _mae(actual, forecasted) == 0.1

    @pytest.mark.parametrize("bad_bins", [0, -1, -10, True, False, 2.5, "10"])
    def test_psi_rejects_invalid_bins(self, bad_bins: Any) -> None:
        with pytest.raises(ValueError, match="bins"):
            population_stability_index([1.0, 2.0], [1.0, 2.0], bins=bad_bins)
        # Also rejects invalid bins even on empty inputs
        with pytest.raises(ValueError, match="bins"):
            population_stability_index([], [], bins=bad_bins)

    def test_psi_bins_one_returns_zero(self) -> None:
        assert (
            population_stability_index([1.0, 2.0, 3.0], [4.0, 5.0, 6.0], bins=1) == 0.0
        )

    @pytest.mark.parametrize(
        "bad_val",
        [float("nan"), float("inf"), float("-inf"), True, False, 10**400, -(10**400)],
    )
    def test_psi_rejects_non_finite_and_bool(self, bad_val: Any) -> None:
        with pytest.raises(ValueError):
            population_stability_index([1.0, bad_val, 3.0], [1.0, 2.0, 3.0])
        with pytest.raises(ValueError):
            population_stability_index([1.0, 2.0, 3.0], [1.0, bad_val, 3.0])

    def test_psi_handles_extreme_finite_float_span(self) -> None:
        psi = population_stability_index([-1e308, -1e308], [1e308, 1e308], bins=4)
        assert _is_finite_number(psi)
        assert psi > 0.25

    def test_psi_handles_subnormal_span_without_zero_division(self) -> None:
        psi = population_stability_index([0.0], [5e-324], bins=10)
        assert _is_finite_number(psi)
        assert psi > 0.25

        psi_symmetric = population_stability_index(
            [-5e-324, 0.0], [0.0, 5e-324], bins=10
        )
        assert _is_finite_number(psi_symmetric)
        assert psi_symmetric > 0.25

    @pytest.mark.parametrize(
        "bad_psi",
        [
            float("nan"),
            float("inf"),
            float("-inf"),
            True,
            False,
            10**400,
            -(10**400),
            "0.1",
            None,
        ],
    )
    def test_drift_verdict_rejects_non_finite_and_bool(self, bad_psi: Any) -> None:
        with pytest.raises(ValueError, match="psi"):
            drift_verdict(bad_psi)

    def test_accuracy_trend_guards_malformed_entries_and_metrics(self) -> None:
        experiments: list[Any] = [
            None,
            "not-a-dict",
            {"id": "bad-results", "created_at": "2026-01-01", "results": "corrupt"},
            {
                "id": "bad-metrics",
                "created_at": "2026-01-02",
                "results": {"metrics": ["not-a-dict"]},
            },
            {
                "id": "nan-only",
                "created_at": "2026-01-03",
                "results": {"metrics": {"mae": float("nan"), "rmse": float("inf")}},
            },
            {
                "id": "bool-only",
                "created_at": "2026-01-04",
                "results": {"metrics": {"mae": True, "rmse": False}},
            },
            {
                "id": "huge-int-only",
                "created_at": "2026-01-04T12:00",
                "results": {"metrics": {"mae": 10**400, "rmse": -(10**400)}},
            },
            {
                "id": "partial-valid",
                "created_at": "2026-01-06",
                "results": {"metrics": {"mae": 1.25, "rmse": float("nan")}},
            },
            {
                "id": "earlier-valid",
                "created_at": "2026-01-05",
                "results": {"metrics": {"mae": 0.9, "rmse": 1.1}},
            },
        ]
        trend = accuracy_trend(experiments)
        assert [row["experimentId"] for row in trend] == [
            "earlier-valid",
            "partial-valid",
        ]
        assert trend[0] == {
            "experimentId": "earlier-valid",
            "createdAt": "2026-01-05",
            "mae": 0.9,
            "rmse": 1.1,
        }
        assert trend[1] == {
            "experimentId": "partial-valid",
            "createdAt": "2026-01-06",
            "mae": 1.25,
            "rmse": None,
        }

    def test_compute_drift_report_excludes_missing_or_corrupt_forecasts_without_fake_drift(
        self,
    ) -> None:
        # 20 clean zero-residual rows + malformed rows that previously crashed or
        # substituted forecast=0 (which would inject -100.0 residuals -> fake "drift").
        rows: list[Any] = [
            {"actual": 100.0, "forecasted": 100.0} for _ in range(20)
        ] + [
            {"actual": 100.0},  # missing both forecasted and forecast
            {"actual": 100.0, "forecasted": None},
            {"actual": 100.0, "forecasted": "N/A"},
            {"actual": 100.0, "forecasted": float("nan")},
            {"actual": 100.0, "forecasted": float("inf")},
            {"actual": 100.0, "forecasted": True},
            {"actual": False, "forecasted": 100.0},
            {"actual": float("nan"), "forecasted": 100.0},
            {"actual": -1e308, "forecasted": 1e308},  # residual overflows to inf
            {"actual": 10**400, "forecasted": 100.0},
            {"actual": 100.0, "forecasted": -(10**400)},
            None,
            "corrupt-row",
        ]
        report = compute_drift_report(
            {"id": "exp-1", "results": {"forecastRows": rows}},
            [],
        )
        assert report["psi"] == 0.0
        assert report["driftVerdict"] == "stable"
        assert "stable" in report["message"].lower()

    def test_compute_drift_report_requires_20_valid_paired_residuals(self) -> None:
        # 25 total rows, but only 15 valid finite pairs -> must report insufficient data
        rows: list[dict[str, Any]] = [
            {"actual": float(i), "forecasted": float(i) + 0.5} for i in range(15)
        ]
        rows += [{"actual": float(i), "forecasted": None} for i in range(10)]
        report = compute_drift_report(
            {"id": "exp-2", "results": {"forecastRows": rows}},
            [],
        )
        assert report["psi"] == 0.0
        assert report["driftVerdict"] == "stable"
        assert report["message"] == "Not enough data for drift analysis."

    def test_compute_drift_report_falls_back_to_forecast_when_forecasted_is_none(
        self,
    ) -> None:
        rows = [
            {"actual": float(i), "forecasted": None, "forecast": float(i) + 1.0}
            for i in range(20)
        ] + [
            {"actual": float(i), "forecasted": None, "forecast": float(i) + 25.0}
            for i in range(20)
        ]
        report = compute_drift_report(
            {"id": "exp-3", "results": {"forecastRows": rows}},
            [],
        )
        assert report["psi"] > 0.25
        assert report["driftVerdict"] == "drift"
        assert "drift" in report["message"].lower()

    def test_compute_drift_report_warning_verdict(self) -> None:
        # Construct reference vs current residuals with moderate shift (0.1 <= PSI < 0.25)
        ref = [float(i % 5) for i in range(20)]
        cur = [0.0] * 6 + [1.0] * 4 + [2.0] * 4 + [3.0] * 4 + [4.0] * 2
        expected_psi = population_stability_index(ref, cur)
        assert 0.1 <= expected_psi < 0.25

        rows = [{"actual": 0.0, "forecasted": r} for r in ref + cur]
        report = compute_drift_report(
            {"id": "exp-warn", "results": {"forecastRows": rows}},
            [],
        )
        assert report["psi"] == expected_psi
        assert report["driftVerdict"] == "warning"
        assert "shift" in report["message"].lower()
