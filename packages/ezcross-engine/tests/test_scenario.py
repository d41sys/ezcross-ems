"""Tests for the Scenario wrapper."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ezcross_engine import Building, District, ForecastBundle, Scenario
from ezcross_engine.data import EnergyProfile
from ezcross_engine.timeseries import TimeSeries


def _series(kind: str, values: tuple[float, ...]) -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(start + timedelta(hours=i) for i in range(len(values))),
        values=values,
        unit="kW",
        cadence_minutes=60,
        kind=kind,
    )


def test_slice_forecasts() -> None:
    district = District(buildings=(Building(energy_profile=EnergyProfile(values=(1.0, 1.0, 1.0))),), horizon_hours=3)
    forecasts = ForecastBundle(
        demand=_series("electric_demand", (1.0, 2.0, 3.0)),
        pv=_series("pv_generation", (0.0, 1.0, 2.0)),
    )
    scenario = Scenario(
        name="slice-test",
        district=district,
        forecasts=forecasts,
        horizon_hours=2,
        start_offset_hours=1,
    )
    assert scenario.slice_forecasts().demand.values == (2.0, 3.0)


def test_horizon_validation() -> None:
    district = District(buildings=(Building(energy_profile=EnergyProfile(values=(1.0,))),), horizon_hours=1)
    forecasts = ForecastBundle(
        demand=_series("electric_demand", (1.0,)),
        pv=_series("pv_generation", (0.0,)),
    )
    with pytest.raises(ValueError):
        Scenario(
            name="bad",
            district=district,
            forecasts=forecasts,
            horizon_hours=2,
        )
