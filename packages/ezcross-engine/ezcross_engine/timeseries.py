"""Typed time-series primitive used across forecasts, controllers, and results."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, model_validator


class TimeSeries(BaseModel):
    """Immutable numeric time-series with an explicit cadence."""

    model_config = ConfigDict(frozen=True)

    timestamps: tuple[datetime, ...]
    values: tuple[float, ...]
    unit: str
    cadence_minutes: int
    kind: str

    @model_validator(mode="after")
    def _check_consistency(self) -> TimeSeries:
        if len(self.timestamps) != len(self.values):
            raise ValueError("timestamps and values must have equal length")
        if self.cadence_minutes <= 0:
            raise ValueError("cadence_minutes must be positive")
        if len(self.timestamps) < 2:
            return self

        deltas = {
            (self.timestamps[i + 1] - self.timestamps[i]).total_seconds() / 60.0
            for i in range(len(self.timestamps) - 1)
        }
        if deltas != {float(self.cadence_minutes)}:
            raise ValueError(
                f"Non-uniform cadence: {sorted(deltas)} vs declared {self.cadence_minutes} min"
            )
        return self

    def length(self) -> int:
        return len(self.values)

    def to_pandas(self) -> pd.Series:
        return pd.Series(
            list(self.values),
            index=pd.DatetimeIndex(self.timestamps),
            dtype=float,
            name=self.kind,
        )

    @classmethod
    def from_pandas(cls, series: pd.Series, *, unit: str, kind: str) -> TimeSeries:
        if not isinstance(series.index, pd.DatetimeIndex):
            raise ValueError("series index must be a DatetimeIndex")
        if len(series.index) < 2:
            cadence = 60
        else:
            cadence = int((series.index[1] - series.index[0]).total_seconds() / 60)
        return cls(
            timestamps=tuple(ts.to_pydatetime() for ts in series.index),
            values=tuple(float(v) for v in series.astype(float).tolist()),
            unit=unit,
            cadence_minutes=cadence,
            kind=kind,
        )

    def resample(
        self,
        cadence_minutes: int,
        method: Literal["mean", "ffill"] = "mean",
    ) -> TimeSeries:
        if cadence_minutes == self.cadence_minutes:
            return self
        series = self.to_pandas()
        rule = f"{cadence_minutes}min"
        if cadence_minutes > self.cadence_minutes:
            if method == "mean":
                resampled = series.resample(rule).mean()
            elif method == "ffill":
                resampled = series.resample(rule).ffill()
            else:
                raise ValueError(f"Unsupported resample method: {method}")
        else:
            if self.cadence_minutes % cadence_minutes != 0:
                raise ValueError(
                    "Target cadence must evenly divide the source cadence for upsampling"
                )
            if method != "ffill":
                raise ValueError("Upsampling only supports method='ffill'")
            factor = self.cadence_minutes // cadence_minutes
            timestamps: list[datetime] = []
            values: list[float] = []
            for ts, value in zip(self.timestamps, self.values):
                for step in range(factor):
                    timestamps.append(ts + pd.Timedelta(minutes=cadence_minutes * step))
                    values.append(value)
            return TimeSeries(
                timestamps=tuple(t.to_pydatetime() if hasattr(t, "to_pydatetime") else t for t in timestamps),
                values=tuple(values),
                unit=self.unit,
                cadence_minutes=cadence_minutes,
                kind=self.kind,
            )
        return self.from_pandas(resampled, unit=self.unit, kind=self.kind)

    def forward_fill_to(self, target_cadence: int) -> TimeSeries:
        return self.resample(target_cadence, method="ffill")

    def aligned_to(self, other: TimeSeries) -> TimeSeries:
        if self.timestamps == other.timestamps:
            return self
        values: list[float] = []
        for timestamp in other.timestamps:
            matched = None
            for start, value in zip(self.timestamps, self.values):
                end = start + pd.Timedelta(minutes=self.cadence_minutes)
                if start <= timestamp < end:
                    matched = value
                    break
            if matched is None:
                if timestamp < self.timestamps[0]:
                    matched = self.values[0]
                else:
                    matched = self.values[-1]
            values.append(matched)
        return TimeSeries(
            timestamps=other.timestamps,
            values=tuple(values),
            unit=self.unit,
            cadence_minutes=other.cadence_minutes,
            kind=self.kind,
        )
