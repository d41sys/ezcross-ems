"""Tests for engine input containers."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from ezcross_engine.data import (
    CarbonIntensity,
    ForecastBundle,
    PricingSchedule,
    WeatherData,
)
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...], *, unit: str = "kW") -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit=unit,
        cadence_minutes=60,
        kind=kind,
    )


class TestPricingSchedule:
    def test_mismatched_lengths_raises(self) -> None:
        with pytest.raises(ValidationError):
            PricingSchedule(import_prices=(0.1, 0.2), export_prices=(0.05,))


class TestWeatherData:
    def test_mismatched_irradiance_raises(self) -> None:
        with pytest.raises(ValidationError):
            WeatherData(temperature_c=(10.0, 11.0), irradiance_wm2=(100.0,))


class TestForecastBundle:
    def test_construction_from_timeseries(self) -> None:
        bundle = ForecastBundle(
            demand=_series("electric_demand", (2.0, 2.0, 2.0)),
            pv=_series("pv_generation", (1.0, 1.0, 1.0)),
            price=_series("price", (0.1, 0.1, 0.1), unit="EUR/kWh"),
        )
        assert bundle.horizon_hours == 3
        assert bundle.pv_p50 == (1.0, 1.0, 1.0)

    def test_legacy_construction_is_coerced(self) -> None:
        bundle = ForecastBundle(
            pv_p10=(0.5, 0.5),
            pv_p50=(1.0, 1.0),
            pv_p90=(1.5, 1.5),
            demand=(2.0, 2.0),
            pricing=PricingSchedule(import_prices=(0.1, 0.2), export_prices=(0.05, 0.06)),
            carbon=CarbonIntensity(values=(0.3, 0.4)),
        )
        assert bundle.demand.kind == "electric_demand"
        assert bundle.pv.kind == "pv_generation"
        assert bundle.price is not None
        assert bundle.carbon is not None

    def test_slice(self) -> None:
        bundle = ForecastBundle(
            demand=_series("electric_demand", (2.0, 3.0, 4.0)),
            pv=_series("pv_generation", (1.0, 2.0, 3.0)),
        )
        sliced = bundle.slice(1, 3)
        assert sliced.demand.values == (3.0, 4.0)
        assert sliced.pv.values == (2.0, 3.0)
