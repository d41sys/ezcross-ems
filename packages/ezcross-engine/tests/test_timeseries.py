"""Tests for the typed TimeSeries primitive."""

from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest
from pydantic import ValidationError

from ezcross_engine.timeseries import TimeSeries


def _stamps(start: datetime, n: int, minutes: int) -> tuple[datetime, ...]:
    return tuple(start + timedelta(minutes=minutes * i) for i in range(n))


class TestConstruction:
    def test_valid_15min(self) -> None:
        start = datetime(2021, 1, 1)
        ts = TimeSeries(
            timestamps=_stamps(start, 4, 15),
            values=(1.0, 2.0, 3.0, 4.0),
            unit="kW",
            cadence_minutes=15,
            kind="electric_demand",
        )
        assert ts.length() == 4
        assert ts.cadence_minutes == 15

    def test_mismatched_lengths_raises(self) -> None:
        start = datetime(2021, 1, 1)
        with pytest.raises(ValidationError):
            TimeSeries(
                timestamps=_stamps(start, 4, 15),
                values=(1.0, 2.0, 3.0),
                unit="kW",
                cadence_minutes=15,
                kind="electric_demand",
            )

    def test_irregular_cadence_raises(self) -> None:
        start = datetime(2021, 1, 1)
        bad = (start, start + timedelta(minutes=15), start + timedelta(minutes=40))
        with pytest.raises(ValidationError):
            TimeSeries(
                timestamps=bad,
                values=(1.0, 2.0, 3.0),
                unit="kW",
                cadence_minutes=15,
                kind="electric_demand",
            )

    def test_declared_cadence_mismatch_raises(self) -> None:
        start = datetime(2021, 1, 1)
        with pytest.raises(ValidationError):
            TimeSeries(
                timestamps=_stamps(start, 4, 15),
                values=(1.0, 2.0, 3.0, 4.0),
                unit="kW",
                cadence_minutes=60,  # wrong
                kind="electric_demand",
            )

    def test_single_point_allowed(self) -> None:
        ts = TimeSeries(
            timestamps=(datetime(2021, 1, 1),),
            values=(5.0,),
            unit="kW",
            cadence_minutes=15,
            kind="price",
        )
        assert ts.length() == 1

    def test_immutable(self) -> None:
        start = datetime(2021, 1, 1)
        ts = TimeSeries(
            timestamps=_stamps(start, 2, 15),
            values=(1.0, 2.0),
            unit="kW",
            cadence_minutes=15,
            kind="electric_demand",
        )
        with pytest.raises(Exception):
            ts.values = (99.0, 99.0)  # type: ignore[misc]


class TestResample:
    def test_15min_to_hourly_mean(self) -> None:
        start = datetime(2021, 1, 1)
        ts = TimeSeries(
            timestamps=_stamps(start, 8, 15),  # 2 hours of 15-min data
            values=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0),
            unit="kW",
            cadence_minutes=15,
            kind="electric_demand",
        )
        resampled = ts.resample(60, method="mean")
        assert resampled.cadence_minutes == 60
        assert resampled.length() == 2
        assert resampled.values[0] == pytest.approx(2.5)  # mean(1,2,3,4)
        assert resampled.values[1] == pytest.approx(6.5)  # mean(5,6,7,8)

    def test_hourly_ffill_to_15min(self) -> None:
        start = datetime(2021, 1, 1)
        ts = TimeSeries(
            timestamps=_stamps(start, 2, 60),
            values=(10.0, 20.0),
            unit="EUR/kWh",
            cadence_minutes=60,
            kind="price",
        )
        filled = ts.forward_fill_to(15)
        assert filled.cadence_minutes == 15
        assert filled.length() == 8
        assert filled.values == (10.0, 10.0, 10.0, 10.0, 20.0, 20.0, 20.0, 20.0)


class TestAlignedTo:
    def test_aligned_to_other(self) -> None:
        start = datetime(2021, 1, 1)
        # Reference: 4 × 15-min steps
        ref = TimeSeries(
            timestamps=_stamps(start, 4, 15),
            values=(0.0, 0.0, 0.0, 0.0),
            unit="kW",
            cadence_minutes=15,
            kind="electric_demand",
        )
        # Price: hourly (1 point)
        price_hourly = TimeSeries(
            timestamps=(start,),
            values=(10.0,),
            unit="EUR/kWh",
            cadence_minutes=60,
            kind="price",
        )
        aligned = price_hourly.aligned_to(ref)
        assert aligned.cadence_minutes == 15
        assert aligned.length() == 4
        assert aligned.values == (10.0, 10.0, 10.0, 10.0)
        assert aligned.timestamps == ref.timestamps


class TestPandasRoundtrip:
    def test_to_pandas(self) -> None:
        start = datetime(2021, 1, 1)
        ts = TimeSeries(
            timestamps=_stamps(start, 3, 15),
            values=(1.0, 2.0, 3.0),
            unit="kW",
            cadence_minutes=15,
            kind="electric_demand",
        )
        s = ts.to_pandas()
        assert isinstance(s, pd.Series)
        assert len(s) == 3
        assert s.iloc[0] == 1.0
        assert s.index[0] == pd.Timestamp(start)

    def test_from_pandas(self) -> None:
        idx = pd.date_range("2021-01-01", periods=4, freq="15min")
        s = pd.Series([1.0, 2.0, 3.0, 4.0], index=idx)
        ts = TimeSeries.from_pandas(s, unit="kW", kind="electric_demand")
        assert ts.length() == 4
        assert ts.cadence_minutes == 15
        assert ts.values == (1.0, 2.0, 3.0, 4.0)
