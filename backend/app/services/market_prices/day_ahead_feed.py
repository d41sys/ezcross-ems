"""Day-ahead electricity price feed adapter (Energy-Charts / Fraunhofer ISE).

Energy-Charts (https://api.energy-charts.info) publishes real European
day-ahead electricity spot prices (EPEX SPOT / ENTSO-E Transparency Platform)
under CC-BY with no API key required.

This adapter mirrors ``app.services.weather.open_meteo``:
- strict input validation for bidding zones, date windows, and resolutions,
- bounded in-process LRU response cache (``MAX_CACHE_ENTRIES = 256``),
- bounded retries on transient transport / 429 / 5xx failures,
- explicit ``DayAheadPriceError`` on any failure — never invents synthetic prices.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, date, datetime

import httpx

from app.core.config import settings

DEFAULT_SOURCE = "Energy-Charts (Fraunhofer ISE / ENTSO-E)"
_MAX_RETRIES = 3
MAX_CACHE_ENTRIES = 256
MAX_RANGE_DAYS = 366
SUPPORTED_RESOLUTIONS: frozenset[int] = frozenset({15, 60})


@dataclass(frozen=True)
class BiddingZoneInfo:
    """Static metadata for a supported European electricity bidding zone."""

    code: str
    name: str
    country: str
    eic: str
    currency: str
    default_resolution_minutes: int


BIDDING_ZONES: dict[str, BiddingZoneInfo] = {
    "NL": BiddingZoneInfo(
        code="NL",
        name="Netherlands",
        country="NL",
        eic="10YNL----------L",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "BE": BiddingZoneInfo(
        code="BE",
        name="Belgium",
        country="BE",
        eic="10YBE----------2",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "SE1": BiddingZoneInfo(
        code="SE1",
        name="Sweden SE1 (Lulea)",
        country="SE",
        eic="10Y1001A1001A44P",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "SE2": BiddingZoneInfo(
        code="SE2",
        name="Sweden SE2 (Sundsvall)",
        country="SE",
        eic="10Y1001A1001A45N",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "SE3": BiddingZoneInfo(
        code="SE3",
        name="Sweden SE3 (Stockholm)",
        country="SE",
        eic="10Y1001A1001A46L",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "SE4": BiddingZoneInfo(
        code="SE4",
        name="Sweden SE4 (Malmo)",
        country="SE",
        eic="10Y1001A1001A47J",
        currency="EUR",
        default_resolution_minutes=15,
    ),
    "DE-LU": BiddingZoneInfo(
        code="DE-LU",
        name="Germany / Luxembourg",
        country="DE",
        eic="10Y1001A1001A82H",
        currency="EUR",
        default_resolution_minutes=15,
    ),
}


class DayAheadPriceError(RuntimeError):
    """Raised when day-ahead price data cannot be fetched, validated, or parsed."""


class DayAheadPriceValidationError(DayAheadPriceError):
    """Raised when caller-supplied parameters are invalid (maps to HTTP 422)."""


@dataclass(frozen=True)
class DayAheadPriceSeries:
    """Validated day-ahead electricity price series with real summary statistics."""

    zone: str
    country: str
    currency: str
    resolution_minutes: int
    native_resolution_minutes: int
    source: str
    cached: bool
    timestamps: list[str]
    prices_eur_mwh: list[float]
    prices_eur_kwh: list[float]
    mean_eur_mwh: float
    min_eur_mwh: float
    max_eur_mwh: float
    peak_spread_eur_mwh: float
    negative_price_steps: int
    step_count: int


@dataclass(frozen=True)
class _CachedRawSeries:
    """Immutable validated provider payload stored in the bounded LRU cache."""

    unix_seconds: tuple[int, ...]
    prices_eur_mwh: tuple[float, ...]
    native_resolution_minutes: int
    source: str


# Bounded LRU in-process response cache; key = (api_url, zone_code, start_iso, end_iso).
_CACHE: OrderedDict[tuple[str, ...], _CachedRawSeries] = OrderedDict()


def clear_cache() -> None:
    """Clear the in-process day-ahead price response cache."""
    _CACHE.clear()


def _validate_zone(zone: object) -> BiddingZoneInfo:
    if not isinstance(zone, str) or not zone.strip():
        raise DayAheadPriceValidationError(
            f"Invalid bidding zone: expected one of {sorted(BIDDING_ZONES)}, got {zone!r}"
        )
    normalized = zone.strip().upper()
    info = BIDDING_ZONES.get(normalized)
    if info is None:
        raise DayAheadPriceValidationError(
            f"Unsupported bidding zone '{zone}'. Supported: {sorted(BIDDING_ZONES)}"
        )
    return info


def _normalize_date(name: str, value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise DayAheadPriceValidationError(
                f"Invalid {name}: expected ISO date YYYY-MM-DD, got {value!r}"
            ) from exc
    raise DayAheadPriceValidationError(
        f"Invalid {name}: expected date, datetime, or ISO date string, got {type(value).__name__}"
    )


def _validate_date_range(start_date: object, end_date: object) -> tuple[date, date]:
    start_d = _normalize_date("start_date", start_date)
    end_d = _normalize_date("end_date", end_date)
    if start_d > end_d:
        raise DayAheadPriceValidationError(
            f"start_date ({start_d.isoformat()}) must not be after end_date ({end_d.isoformat()})"
        )
    days = (end_d - start_d).days + 1
    if days > MAX_RANGE_DAYS:
        raise DayAheadPriceValidationError(
            f"Date range spans {days} days; maximum supported span is {MAX_RANGE_DAYS} days"
        )
    return start_d, end_d


def _validate_resolution(resolution_minutes: object) -> int:
    if (
        isinstance(resolution_minutes, bool)
        or not isinstance(resolution_minutes, int)
        or resolution_minutes not in SUPPORTED_RESOLUTIONS
    ):
        raise DayAheadPriceValidationError(
            f"Invalid resolution_minutes: expected one of {sorted(SUPPORTED_RESOLUTIONS)}, "
            f"got {resolution_minutes!r}"
        )
    return resolution_minutes


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or status_code >= 500


def _request(url: str, params: dict[str, str]) -> dict[str, object]:
    """GET JSON from Energy-Charts, retrying only transient network / 429 / 5xx errors."""
    last_error: Exception | None = None
    for _attempt in range(_MAX_RETRIES):
        try:
            response = httpx.get(
                url,
                params=params,
                timeout=settings.DAY_AHEAD_PRICE_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            if status_code is not None and _is_retryable_status(status_code):
                last_error = exc
                continue
            raise DayAheadPriceError(
                f"Day-ahead price request failed with HTTP {status_code}: {exc}"
            ) from exc
        except httpx.TransportError as exc:
            last_error = exc
            continue
        except httpx.HTTPError as exc:
            raise DayAheadPriceError(f"Day-ahead price request failed: {exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise DayAheadPriceError(
                f"Day-ahead price provider returned invalid JSON: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise DayAheadPriceError(
                "Day-ahead price provider returned a non-object payload"
            )
        return payload

    raise DayAheadPriceError(
        f"Day-ahead price request failed after {_MAX_RETRIES} attempts: {last_error}"
    ) from last_error


def _parse_unix_timestamp(raw_value: object, *, index: int) -> int:
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise DayAheadPriceError(
            f"Provider 'unix_seconds' has invalid timestamp at index {index}: {raw_value!r}"
        )
    parsed = float(raw_value)
    if not math.isfinite(parsed):
        raise DayAheadPriceError(
            f"Provider 'unix_seconds' has non-finite timestamp at index {index}: {raw_value!r}"
        )
    return int(round(parsed))


def _parse_price_value(raw_value: object, *, index: int) -> float | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
        raise DayAheadPriceError(
            f"Provider 'price' has invalid numeric value at index {index}: {raw_value!r}"
        )
    parsed = float(raw_value)
    if not math.isfinite(parsed):
        raise DayAheadPriceError(
            f"Provider 'price' has non-finite value at index {index}: {raw_value!r}"
        )
    return parsed


def _infer_native_resolution_minutes(unix_seconds: list[int]) -> int:
    if len(unix_seconds) < 2:
        return 60
    deltas = [
        right - left
        for left, right in zip(unix_seconds, unix_seconds[1:], strict=False)
        if right > left
    ]
    if not deltas:
        raise DayAheadPriceError(
            "Provider returned non-increasing timestamps; cannot infer resolution"
        )
    median_delta_sec = sorted(deltas)[len(deltas) // 2]
    resolution = max(1, int(round(median_delta_sec / 60)))
    return resolution


def _parse_provider_payload(payload: dict[str, object]) -> _CachedRawSeries:
    raw_timestamps = payload.get("unix_seconds")
    raw_prices = payload.get("price")

    if not isinstance(raw_timestamps, list) or not isinstance(raw_prices, list):
        raise DayAheadPriceError(
            "Day-ahead price response missing 'unix_seconds' or 'price' arrays"
        )
    if len(raw_timestamps) != len(raw_prices):
        raise DayAheadPriceError(
            f"Provider 'price' length ({len(raw_prices)}) does not match "
            f"'unix_seconds' length ({len(raw_timestamps)})"
        )
    if len(raw_timestamps) == 0:
        raise DayAheadPriceError(
            "Day-ahead price provider returned no data for the requested window"
        )

    pairs: list[tuple[int, float]] = []
    seen_timestamps: set[int] = set()
    for idx, (raw_ts, raw_price) in enumerate(
        zip(raw_timestamps, raw_prices, strict=True)
    ):
        ts = _parse_unix_timestamp(raw_ts, index=idx)
        price = _parse_price_value(raw_price, index=idx)
        if price is None:
            continue
        if ts in seen_timestamps:
            raise DayAheadPriceError(
                f"Provider returned duplicate timestamp {ts} at index {idx}"
            )
        seen_timestamps.add(ts)
        pairs.append((ts, price))

    if not pairs:
        raise DayAheadPriceError(
            "Day-ahead price provider returned only empty/null price entries for the requested window"
        )

    pairs.sort(key=lambda item: item[0])
    unix_seconds = [ts for ts, _ in pairs]
    prices = [price for _, price in pairs]
    native_resolution = _infer_native_resolution_minutes(unix_seconds)

    return _CachedRawSeries(
        unix_seconds=tuple(unix_seconds),
        prices_eur_mwh=tuple(prices),
        native_resolution_minutes=native_resolution,
        source=DEFAULT_SOURCE,
    )


def _reaches_end_of(raw: _CachedRawSeries, end_date: date) -> bool:
    """Whether the last day is there. In local time it ends up to two hours before UTC's."""
    last_hours = datetime(
        end_date.year, end_date.month, end_date.day, 22, tzinfo=UTC
    ).timestamp()
    return raw.unix_seconds[-1] + raw.native_resolution_minutes * 60 >= last_hours


def _resample_series(
    unix_seconds: tuple[int, ...],
    prices_eur_mwh: tuple[float, ...],
    *,
    native_resolution_minutes: int,
    target_resolution_minutes: int,
) -> tuple[list[int], list[float]]:
    if native_resolution_minutes == target_resolution_minutes:
        return list(unix_seconds), list(prices_eur_mwh)

    if target_resolution_minutes == 60 and native_resolution_minutes < 60:
        # Exact arithmetic mean over each UTC hour bucket.
        buckets: dict[int, list[float]] = {}
        for ts, price in zip(unix_seconds, prices_eur_mwh, strict=True):
            hour_ts = ts - (ts % 3600)
            buckets.setdefault(hour_ts, []).append(price)
        ordered_hours = sorted(buckets)
        averaged = [sum(buckets[h]) / len(buckets[h]) for h in ordered_hours]
        return ordered_hours, averaged

    if (
        target_resolution_minutes == 15
        and native_resolution_minutes > 15
        and native_resolution_minutes % 15 == 0
    ):
        # Expand each settlement interval into equal 15-min steps carrying the
        # interval settlement price (native_resolution_minutes remains annotated).
        substeps = native_resolution_minutes // 15
        expanded_ts: list[int] = []
        expanded_prices: list[float] = []
        for ts, price in zip(unix_seconds, prices_eur_mwh, strict=True):
            for step_idx in range(substeps):
                expanded_ts.append(ts + step_idx * 900)
                expanded_prices.append(price)
        return expanded_ts, expanded_prices

    raise DayAheadPriceError(
        f"Cannot convert provider native {native_resolution_minutes}-minute series "
        f"to {target_resolution_minutes}-minute resolution"
    )


def _build_series(
    zone_info: BiddingZoneInfo,
    raw: _CachedRawSeries,
    *,
    resolution_minutes: int,
    cached: bool,
) -> DayAheadPriceSeries:
    resampled_ts, resampled_prices = _resample_series(
        raw.unix_seconds,
        raw.prices_eur_mwh,
        native_resolution_minutes=raw.native_resolution_minutes,
        target_resolution_minutes=resolution_minutes,
    )
    timestamps = [
        datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        for ts in resampled_ts
    ]
    prices_eur_mwh = [float(p) for p in resampled_prices]
    prices_eur_kwh = [p / 1000.0 for p in prices_eur_mwh]

    step_count = len(prices_eur_mwh)
    mean_eur_mwh = sum(prices_eur_mwh) / step_count
    min_eur_mwh = min(prices_eur_mwh)
    max_eur_mwh = max(prices_eur_mwh)
    peak_spread_eur_mwh = max_eur_mwh - min_eur_mwh
    negative_price_steps = sum(1 for p in prices_eur_mwh if p < 0.0)

    return DayAheadPriceSeries(
        zone=zone_info.code,
        country=zone_info.country,
        currency=zone_info.currency,
        resolution_minutes=resolution_minutes,
        native_resolution_minutes=raw.native_resolution_minutes,
        source=raw.source,
        cached=cached,
        timestamps=timestamps,
        prices_eur_mwh=prices_eur_mwh,
        prices_eur_kwh=prices_eur_kwh,
        mean_eur_mwh=mean_eur_mwh,
        min_eur_mwh=min_eur_mwh,
        max_eur_mwh=max_eur_mwh,
        peak_spread_eur_mwh=peak_spread_eur_mwh,
        negative_price_steps=negative_price_steps,
        step_count=step_count,
    )


def fetch_day_ahead_prices(
    *,
    zone: str,
    start_date: date | datetime | str,
    end_date: date | datetime | str,
    resolution_minutes: int = 15,
) -> DayAheadPriceSeries:
    """Fetch day-ahead electricity spot prices for a bidding zone and date range.

    Args:
        zone: Bidding zone code (e.g. ``NL``, ``BE``, ``SE1``..``SE4``, ``DE-LU``).
        start_date: Inclusive window start (date, datetime, or ``YYYY-MM-DD``).
        end_date: Inclusive window end (date, datetime, or ``YYYY-MM-DD``).
        resolution_minutes: Requested output cadence (``15`` or ``60``).

    Returns:
        :class:`DayAheadPriceSeries` with UTC ISO-8601 timestamps, EUR/MWh and
        EUR/kWh arrays, native resolution annotation, cache indicator, and
        summary statistics.

    Raises:
        DayAheadPriceValidationError: On invalid zone, date range, or resolution.
        DayAheadPriceError: On upstream HTTP/transport failure or malformed payload.
    """
    zone_info = _validate_zone(zone)
    start_d, end_d = _validate_date_range(start_date, end_date)
    validated_resolution = _validate_resolution(resolution_minutes)

    api_url = settings.DAY_AHEAD_PRICE_API_URL
    start_iso = start_d.isoformat()
    end_iso = end_d.isoformat()
    cache_key: tuple[str, ...] = (api_url, zone_info.code, start_iso, end_iso)

    cached_raw = _CACHE.get(cache_key)
    if cached_raw is not None:
        _CACHE.move_to_end(cache_key)
        return _build_series(
            zone_info,
            cached_raw,
            resolution_minutes=validated_resolution,
            cached=True,
        )

    payload = _request(
        api_url,
        {
            "bzn": zone_info.code,
            "start": start_iso,
            "end": end_iso,
        },
    )
    raw = _parse_provider_payload(payload)

    # The prices of tomorrow appear in the afternoon. Until then an answer is not kept.
    if _reaches_end_of(raw, end_d):
        _CACHE[cache_key] = raw
        _CACHE.move_to_end(cache_key)
    while len(_CACHE) > max(0, MAX_CACHE_ENTRIES):
        _CACHE.popitem(last=False)

    return _build_series(
        zone_info,
        raw,
        resolution_minutes=validated_resolution,
        cached=False,
    )
