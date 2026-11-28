"""Immutable data containers for engine inputs."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ezcross_engine.timeseries import TimeSeries


def _legacy_timestamps(length: int, cadence_minutes: int) -> tuple[datetime, ...]:
    start = datetime(2021, 1, 1)
    return tuple(start + timedelta(minutes=cadence_minutes * i) for i in range(length))


class EnergyProfile(BaseModel):
    """Deprecated shim kept for compatibility with older engine scaffolding."""

    model_config = ConfigDict(frozen=True)

    values: tuple[float, ...] = Field(default_factory=tuple)
    carrier: str = Field(default="electricity")
    unit: str = Field(default="kWh")
    cadence_minutes: int = Field(default=60, gt=0)

    @property
    def horizon_hours(self) -> int:
        return len(self.values)

    @property
    def total(self) -> float:
        return sum(self.values)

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

    temperature_c: tuple[float, ...]
    irradiance_wm2: tuple[float, ...] | None = None
    wind_speed_ms: tuple[float, ...] | None = None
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

    import_prices: tuple[float, ...]
    export_prices: tuple[float, ...]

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

    values: tuple[float, ...]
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
            length = len(payload["demand"])
            payload["demand"] = TimeSeries(
                timestamps=_legacy_timestamps(length, 60),
                values=tuple(float(v) for v in payload["demand"]),
                unit="kW",
                cadence_minutes=60,
                kind="electric_demand",
            )
        if "pv_p50" in payload and "pv" not in payload:
            pv_values = tuple(float(v) for v in payload["pv_p50"])
            payload["pv"] = TimeSeries(
                timestamps=_legacy_timestamps(len(pv_values), 60),
                values=pv_values,
                unit="kW",
                cadence_minutes=60,
                kind="pv_generation",
            )
        if "pricing" in payload and payload["pricing"] is not None and "price" not in payload:
            pricing: PricingSchedule = payload["pricing"]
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
        if "weather" in payload and payload["weather"] is not None and "outdoor_temperature" not in payload:
            weather: WeatherData = payload["weather"]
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
        for name, ts in [
            ("pv", self.pv),
            ("price", self.price),
            ("carbon", self.carbon),
            ("outdoor_temperature", self.outdoor_temperature),
            ("pricing_export", self.pricing_export),
        ]:
            if ts is not None and ts.aligned_to(self.demand).timestamps != ref:
                raise ValueError(f"{name} timestamps do not align to demand")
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
        def _slice(ts: TimeSeries | None) -> TimeSeries | None:
            if ts is None:
                return None
            return TimeSeries(
                timestamps=ts.timestamps[start:stop],
                values=ts.values[start:stop],
                unit=ts.unit,
                cadence_minutes=ts.cadence_minutes,
                kind=ts.kind,
            )

        return ForecastBundle(
            demand=_slice(self.demand),
            pv=_slice(self.pv),
            price=_slice(self.price),
            carbon=_slice(self.carbon),
            outdoor_temperature=_slice(self.outdoor_temperature),
            weather=self.weather,
            pricing=self.pricing,
            pricing_export=_slice(self.pricing_export),
        )
