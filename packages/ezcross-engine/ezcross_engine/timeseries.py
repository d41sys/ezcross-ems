"""Typed time-series primitive used across forecasts, controllers, and results."""

from __future__ import annotations

from bisect import bisect_right
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

import pandas as pd  # type: ignore[import-untyped]
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _reject_bool(value: object) -> object:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError("Boolean value is not allowed for a numeric field")
    return value


FiniteFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(allow_inf_nan=False)
]
PositiveInt = Annotated[int, BeforeValidator(_reject_bool), Field(gt=0)]


def _is_tz_aware(ts: datetime) -> bool:
    return ts.tzinfo is not None and ts.utcoffset() is not None


def _to_utc(ts: datetime) -> datetime:
    """Normalize tz-aware timestamps to UTC for exact elapsed-time arithmetic."""
    return ts.astimezone(UTC) if _is_tz_aware(ts) else ts


class TimeSeries(BaseModel):
    """Immutable numeric time-series with an explicit cadence."""

    model_config = ConfigDict(frozen=True)

    timestamps: tuple[datetime, ...]
    values: tuple[FiniteFloat, ...]
    unit: str
    cadence_minutes: PositiveInt
    kind: str

    @model_validator(mode="after")
    def _check_consistency(self) -> TimeSeries:
        if len(self.timestamps) != len(self.values):
            raise ValueError("timestamps and values must have equal length")
        if not self.unit.strip():
            raise ValueError("unit must be a non-empty string")
        if not self.kind.strip():
            raise ValueError("kind must be a non-empty string")
        if len(self.timestamps) < 2:
            return self

        aware_flags = {_is_tz_aware(ts) for ts in self.timestamps}
        if len(aware_flags) > 1:
            raise ValueError(
                "timestamps must not mix timezone-aware and timezone-naive datetimes"
            )

        expected_delta = timedelta(minutes=self.cadence_minutes)
        norm_stamps = tuple(_to_utc(ts) for ts in self.timestamps)
        bad_deltas = {
            (norm_stamps[i + 1] - norm_stamps[i]).total_seconds() / 60.0
            for i in range(len(norm_stamps) - 1)
            if (norm_stamps[i + 1] - norm_stamps[i]) != expected_delta
        }
        if bad_deltas:
            raise ValueError(
                f"Non-uniform cadence: {sorted(bad_deltas)} vs "
                f"declared {self.cadence_minutes} min"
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
    def from_pandas(
        cls,
        series: pd.Series,
        *,
        unit: str,
        kind: str,
        cadence_minutes: int | None = None,
    ) -> TimeSeries:
        if not isinstance(series.index, pd.DatetimeIndex):
            raise ValueError("series index must be a DatetimeIndex")
        if series.index.isna().any():
            raise ValueError("series index must not contain NaT values")
        if pd.api.types.is_bool_dtype(series.dtype):
            raise ValueError("Boolean series is not allowed for numeric TimeSeries")
        raw_values = series.tolist()
        for item in raw_values:
            if isinstance(item, bool) or type(item).__name__ in ("bool", "bool_"):
                raise ValueError("Boolean value is not allowed for numeric TimeSeries")

        if cadence_minutes is not None:
            if isinstance(cadence_minutes, bool) or not isinstance(
                cadence_minutes, int
            ):
                raise ValueError("cadence_minutes must be a positive integer")
            cadence = cadence_minutes
        elif len(series.index) < 2:
            cadence = 60
        else:
            delta_seconds = (series.index[1] - series.index[0]).total_seconds()
            if delta_seconds <= 0.0 or delta_seconds % 60.0 != 0.0:
                raise ValueError(
                    f"Series cadence must be a positive integer number of minutes, "
                    f"got {delta_seconds} seconds"
                )
            cadence = int(delta_seconds // 60.0)

        return cls(
            timestamps=tuple(ts.to_pydatetime() for ts in series.index),
            values=tuple(float(v) for v in raw_values),
            unit=unit,
            cadence_minutes=cadence,
            kind=kind,
        )

    def resample(
        self,
        cadence_minutes: int,
        method: Literal["mean", "ffill"] = "mean",
    ) -> TimeSeries:
        if (
            isinstance(cadence_minutes, bool)
            or not isinstance(cadence_minutes, int)
            or cadence_minutes <= 0
        ):
            raise ValueError("cadence_minutes must be a positive integer")
        if method not in ("mean", "ffill"):
            raise ValueError(f"Unsupported resample method: {method}")
        if cadence_minutes == self.cadence_minutes:
            return self
        if not self.timestamps:
            if cadence_minutes < self.cadence_minutes:
                if self.cadence_minutes % cadence_minutes != 0:
                    raise ValueError(
                        "Target cadence must evenly divide the source cadence "
                        "for upsampling"
                    )
                if method != "ffill":
                    raise ValueError("Upsampling only supports method='ffill'")
            return TimeSeries(
                timestamps=(),
                values=(),
                unit=self.unit,
                cadence_minutes=cadence_minutes,
                kind=self.kind,
            )

        if cadence_minutes > self.cadence_minutes:
            series = self.to_pandas()
            rule = f"{cadence_minutes}min"
            if method == "mean":
                resampled = series.resample(rule).mean()
            else:
                resampled = series.resample(rule, origin="start").ffill()
            return self.from_pandas(
                resampled,
                unit=self.unit,
                kind=self.kind,
                cadence_minutes=cadence_minutes,
            )

        if self.cadence_minutes % cadence_minutes != 0:
            raise ValueError(
                "Target cadence must evenly divide the source cadence for upsampling"
            )
        if method != "ffill":
            raise ValueError("Upsampling only supports method='ffill'")
        factor = self.cadence_minutes // cadence_minutes
        timestamps: list[datetime] = []
        values: list[float] = []
        for ts, value in zip(self.timestamps, self.values, strict=True):
            if _is_tz_aware(ts):
                base_utc = ts.astimezone(UTC)
                tz = ts.tzinfo
                for step in range(factor):
                    timestamps.append(
                        (
                            base_utc + timedelta(minutes=cadence_minutes * step)
                        ).astimezone(tz)
                    )
                    values.append(value)
            else:
                for step in range(factor):
                    timestamps.append(ts + timedelta(minutes=cadence_minutes * step))
                    values.append(value)
        return TimeSeries(
            timestamps=tuple(timestamps),
            values=tuple(values),
            unit=self.unit,
            cadence_minutes=cadence_minutes,
            kind=self.kind,
        )

    def forward_fill_to(self, target_cadence: int) -> TimeSeries:
        return self.resample(target_cadence, method="ffill")

    def aligned_to(self, other: TimeSeries) -> TimeSeries:
        if (
            self.timestamps == other.timestamps
            and self.cadence_minutes == other.cadence_minutes
        ):
            return self
        if not other.timestamps:
            return TimeSeries(
                timestamps=(),
                values=(),
                unit=self.unit,
                cadence_minutes=other.cadence_minutes,
                kind=self.kind,
            )
        if not self.timestamps:
            raise ValueError("Cannot align an empty TimeSeries to a non-empty target")
        if _is_tz_aware(self.timestamps[0]) != _is_tz_aware(other.timestamps[0]):
            raise ValueError(
                "Cannot align timezone-aware and timezone-naive TimeSeries"
            )

        src_norm = tuple(_to_utc(ts) for ts in self.timestamps)
        values: list[float] = []
        for timestamp in other.timestamps:
            idx = bisect_right(src_norm, _to_utc(timestamp)) - 1
            if idx < 0:
                idx = 0
            values.append(self.values[idx])
        return TimeSeries(
            timestamps=other.timestamps,
            values=tuple(values),
            unit=self.unit,
            cadence_minutes=other.cadence_minutes,
            kind=self.kind,
        )
