"""Immutable data containers for engine inputs."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from ezcross_engine.timeseries import FiniteFloat, PositiveInt, TimeSeries


def _reject_bool(value: object) -> object:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError("Boolean value is not allowed for a numeric field")
    return value


NonNegativeFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, allow_inf_nan=False)
]


def _coerce_legacy_float_tuple(values: object, *, field_name: str) -> tuple[float, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValueError(f"{field_name} must be a sequence of finite floats")
    result: list[float] = []
    for item in values:
        if isinstance(item, bool) or type(item).__name__ in ("bool", "bool_"):
            raise ValueError(f"{field_name} must not contain boolean values")
        num = float(item)
        if not math.isfinite(num):
            raise ValueError(f"{field_name} must contain only finite floats")
        result.append(num)
    return tuple(result)


def _legacy_timestamps(length: int, cadence_minutes: int) -> tuple[datetime, ...]:
    start = datetime(2021, 1, 1)
    return tuple(start + timedelta(minutes=cadence_minutes * i) for i in range(length))


class EnergyProfile(BaseModel):
    """Deprecated shim kept for compatibility with older engine scaffolding."""

    model_config = ConfigDict(frozen=True)

    values: tuple[FiniteFloat, ...] = Field(default_factory=tuple)
    carrier: str = Field(default="electricity")
    unit: str = Field(default="kWh")
    cadence_minutes: PositiveInt = Field(default=60)

    @property
    def horizon_hours(self) -> int:
        return len(self.values)

    @property
    def total(self) -> float:
        return math.fsum(self.values)

    @property
    def peak(self) -> float:
        return max(self.values, default=0.0)

    def to_timeseries(self, *, kind: str) -> TimeSeries:
        return TimeSeries(
            timestamps=_legacy_timestamps(len(self.values), self.cadence_minutes),
            values=self.values,
            unit=self.unit,
            cadence_minutes=self.cadence_minutes,
            kind=kind,
        )


class WeatherData(BaseModel):
    model_config = ConfigDict(frozen=True)

    temperature_c: tuple[FiniteFloat, ...]
    irradiance_wm2: tuple[NonNegativeFloat, ...] | None = None
    wind_speed_ms: tuple[NonNegativeFloat, ...] | None = None
    country: str = "NL"

    @model_validator(mode="after")
    def _validate_lengths(self) -> WeatherData:
        n = len(self.temperature_c)
        for field_name, values in [
            ("irradiance_wm2", self.irradiance_wm2),
            ("wind_speed_ms", self.wind_speed_ms),
        ]:
            if values is not None and len(values) != n:
                raise ValueError(
                    f"{field_name} length {len(values)} != temperature_c length {n}"
                )
        return self

    @property
    def horizon_hours(self) -> int:
        return len(self.temperature_c)


class PricingSchedule(BaseModel):
    model_config = ConfigDict(frozen=True)

    import_prices: tuple[FiniteFloat, ...]
    export_prices: tuple[FiniteFloat, ...]

    @model_validator(mode="after")
    def _validate_lengths(self) -> PricingSchedule:
        if len(self.import_prices) != len(self.export_prices):
            raise ValueError(
                f"import_prices length {len(self.import_prices)} != "
                f"export_prices length {len(self.export_prices)}"
            )
        return self

    @property
    def horizon_hours(self) -> int:
        return len(self.import_prices)


class CarbonIntensity(BaseModel):
    model_config = ConfigDict(frozen=True)

    values: tuple[NonNegativeFloat, ...]
    country: str = "NL"

    @property
    def horizon_hours(self) -> int:
        return len(self.values)


class ForecastBundle(BaseModel):
    """Aligned forecast inputs built on typed TimeSeries."""

    model_config = ConfigDict(frozen=True)

    demand: TimeSeries
    pv: TimeSeries
    price: TimeSeries | None = None
    carbon: TimeSeries | None = None
    outdoor_temperature: TimeSeries | None = None
    weather: WeatherData | None = None
    pricing: PricingSchedule | None = None
    pricing_export: TimeSeries | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_fields(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        payload = dict(data)
        if "demand" in payload and isinstance(payload["demand"], TimeSeries):
            return payload

        if "demand" in payload and isinstance(payload["demand"], tuple):
            demand_values = _coerce_legacy_float_tuple(
                payload["demand"], field_name="demand"
            )
            payload["demand"] = TimeSeries(
                timestamps=_legacy_timestamps(len(demand_values), 60),
                values=demand_values,
                unit="kW",
                cadence_minutes=60,
                kind="electric_demand",
            )
        if "pv_p50" in payload and "pv" not in payload:
            pv_values = _coerce_legacy_float_tuple(
                payload["pv_p50"], field_name="pv_p50"
            )
            payload["pv"] = TimeSeries(
                timestamps=_legacy_timestamps(len(pv_values), 60),
                values=pv_values,
                unit="kW",
                cadence_minutes=60,
                kind="pv_generation",
            )
        if (
            "pricing" in payload
            and payload["pricing"] is not None
            and "price" not in payload
        ):
            raw_pricing = payload["pricing"]
            pricing = (
                raw_pricing
                if isinstance(raw_pricing, PricingSchedule)
                else PricingSchedule.model_validate(raw_pricing)
            )
            payload["pricing"] = pricing
            payload["price"] = TimeSeries(
                timestamps=_legacy_timestamps(len(pricing.import_prices), 60),
                values=pricing.import_prices,
                unit="EUR/kWh",
                cadence_minutes=60,
                kind="price",
            )
            payload["pricing_export"] = TimeSeries(
                timestamps=_legacy_timestamps(len(pricing.export_prices), 60),
                values=pricing.export_prices,
                unit="EUR/kWh",
                cadence_minutes=60,
                kind="export_price",
            )
        if "carbon" in payload and isinstance(payload["carbon"], CarbonIntensity):
            carbon: CarbonIntensity = payload["carbon"]
            payload["carbon"] = TimeSeries(
                timestamps=_legacy_timestamps(len(carbon.values), 60),
                values=carbon.values,
                unit="kg/kWh",
                cadence_minutes=60,
                kind="co2_intensity",
            )
        if (
            "weather" in payload
            and payload["weather"] is not None
            and "outdoor_temperature" not in payload
        ):
            raw_weather = payload["weather"]
            weather = (
                raw_weather
                if isinstance(raw_weather, WeatherData)
                else WeatherData.model_validate(raw_weather)
            )
            payload["weather"] = weather
            payload["outdoor_temperature"] = TimeSeries(
                timestamps=_legacy_timestamps(len(weather.temperature_c), 60),
                values=weather.temperature_c,
                unit="degC",
                cadence_minutes=60,
                kind="outdoor_temperature",
            )
        return payload

    @model_validator(mode="after")
    def _check_alignment(self) -> ForecastBundle:
        ref = self.demand.timestamps
        ref_cadence = self.demand.cadence_minutes
        for name, ts in (
            ("pv", self.pv),
            ("price", self.price),
            ("carbon", self.carbon),
            ("outdoor_temperature", self.outdoor_temperature),
            ("pricing_export", self.pricing_export),
        ):
            if ts is None:
                continue
            if ts.timestamps != ref:
                raise ValueError(
                    f"{name} timestamps (len={len(ts.timestamps)}) do not align to "
                    f"demand timestamps (len={len(ref)})"
                )
            if ts.cadence_minutes != ref_cadence:
                raise ValueError(
                    f"{name} cadence_minutes ({ts.cadence_minutes}) != "
                    f"demand cadence_minutes ({ref_cadence})"
                )
        if self.weather is not None and self.weather.horizon_hours != len(ref):
            raise ValueError(
                f"weather length ({self.weather.horizon_hours}) != "
                f"demand length ({len(ref)})"
            )
        if self.pricing is not None and self.pricing.horizon_hours != len(ref):
            raise ValueError(
                f"pricing length ({self.pricing.horizon_hours}) != "
                f"demand length ({len(ref)})"
            )
        return self

    @property
    def horizon_hours(self) -> int:
        return self.demand.length()

    @property
    def pv_p50(self) -> tuple[float, ...]:
        return self.pv.values

    @property
    def pv_p10(self) -> tuple[float, ...]:
        return self.pv.values

    @property
    def pv_p90(self) -> tuple[float, ...]:
        return self.pv.values

    def slice(self, start: int, stop: int) -> ForecastBundle:
        if (
            isinstance(start, bool)
            or isinstance(stop, bool)
            or not isinstance(start, int)
            or not isinstance(stop, int)
        ):
            raise ValueError("slice indices start and stop must be integers")
        n = self.horizon_hours
        if start < 0 or stop < start or stop > n:
            raise ValueError(
                f"Invalid slice bounds [{start}:{stop}] for forecast length {n}"
            )

        def _slice_required(ts: TimeSeries) -> TimeSeries:
            return TimeSeries(
                timestamps=ts.timestamps[start:stop],
                values=ts.values[start:stop],
                unit=ts.unit,
                cadence_minutes=ts.cadence_minutes,
                kind=ts.kind,
            )

        def _slice_optional(ts: TimeSeries | None) -> TimeSeries | None:
            if ts is None:
                return None
            return _slice_required(ts)

        sliced_weather = (
            WeatherData(
                temperature_c=self.weather.temperature_c[start:stop],
                irradiance_wm2=(
                    self.weather.irradiance_wm2[start:stop]
                    if self.weather.irradiance_wm2 is not None
                    else None
                ),
                wind_speed_ms=(
                    self.weather.wind_speed_ms[start:stop]
                    if self.weather.wind_speed_ms is not None
                    else None
                ),
                country=self.weather.country,
            )
            if self.weather is not None
            else None
        )
        sliced_pricing = (
            PricingSchedule(
                import_prices=self.pricing.import_prices[start:stop],
                export_prices=self.pricing.export_prices[start:stop],
            )
            if self.pricing is not None
            else None
        )

        return ForecastBundle(
            demand=_slice_required(self.demand),
            pv=_slice_required(self.pv),
            price=_slice_optional(self.price),
            carbon=_slice_optional(self.carbon),
            outdoor_temperature=_slice_optional(self.outdoor_temperature),
            weather=sliced_weather,
            pricing=sliced_pricing,
            pricing_export=_slice_optional(self.pricing_export),
        )
