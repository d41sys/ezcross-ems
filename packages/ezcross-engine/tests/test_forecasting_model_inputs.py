"""Model inputs that silently fell back or crashed: Darts schedule, covariate kind
and precision; ETS on daily data; the Innova gate's issue time (#414)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ezcross_engine.forecasting import innova_m1
from ezcross_engine.forecasting.forecasters import ArtifactForecaster, ForecastContext
from ezcross_engine.forecasting.forecasters.statistical import (
    ExponentialSmoothingForecaster,
)

_HOURLY = dict(rows_per_day=24, resolution_minutes=60)


def _linear_model(rows: int = 24, **kwargs: object) -> object:
    """A Darts linear regression fitted on a scaled ramp: it continues any ramp.

    With ``lags_future_covariates`` it is fitted on a constant covariate, whose
    centred coefficient is zero, so the covariate values never move a forecast.
    """
    darts = pytest.importorskip("darts")
    from darts.models import LinearRegressionModel

    times = pd.date_range("2026-03-26", periods=rows, freq="h")
    train = darts.TimeSeries.from_times_and_values(times, np.arange(rows) / (rows - 1))
    model = LinearRegressionModel(lags=2, **kwargs)
    if kwargs:
        ones = darts.TimeSeries.from_times_and_values(times, np.ones(rows))
        return model.fit(train, future_covariates=ones)
    return model.fit(train)


@pytest.mark.parametrize(
    ("start", "origins"),
    [
        ("2026-03-26T00:00:00+01:00", (24, 48, 72)),
        pytest.param("2026-03-26", (24, 48, 71), id="DST-23-hour-day"),
    ],
)
def test_darts_forecasts_every_scheduled_origin(
    start: str, origins: tuple[int, ...]
) -> None:
    model = _linear_model()
    ctx = ForecastContext(
        values=tuple(float(i) for i in range(96)),
        train_rows=24,
        horizon=6,
        model_horizon_steps=2,
        windows=tuple((origin, 2) for origin in origins),
        start_timestamp=start,
        **_HOURLY,
    )

    result = ArtifactForecaster(model, algorithm_id="linear_regression").predict(ctx)

    assert not result.fallback_triggered, result.fallback_reason
    assert result.point == [
        float(i) for origin in origins for i in range(origin, origin + 2)
    ]


def test_darts_covers_a_short_last_block_with_covariates() -> None:
    """Rolling blocks (24,3) (27,2): the last one needs covariates to row 30."""
    model = _linear_model(lags_future_covariates=[0])
    values = tuple(float(i) for i in range(29))
    ctx = ForecastContext(
        values=values,
        train_rows=24,
        horizon=5,
        model_horizon_steps=3,
        covariates={"weather": (1.0,) * len(values)},
        start_timestamp="2026-03-26",
        **_HOURLY,
    )

    result = ArtifactForecaster(model, algorithm_id="linear_regression").predict(ctx)

    assert not result.fallback_triggered, result.fallback_reason
    assert result.point == pytest.approx([24.0, 25.0, 26.0, 27.0, 28.0], abs=1e-3)


@pytest.mark.parametrize("as_issued", [False, True])
def test_darts_uses_the_covariate_kind_a_random_forest_was_fitted_with(
    as_issued: bool,
) -> None:
    darts = pytest.importorskip("darts")
    from darts.dataprocessing.transformers import Scaler
    from darts.models import RandomForestModel

    times = pd.date_range("2026-01-01", periods=28, freq="h")
    load = tuple(float(i) for i in range(len(times)))
    train = Scaler().fit_transform(
        darts.TimeSeries.from_times_and_values(times[:24], load[:24])
    )
    model = RandomForestModel(
        lags_future_covariates=[0], random_state=42, n_estimators=2
    ).fit(train, future_covariates=train)
    ctx = ForecastContext(
        values=load,
        train_rows=24,
        horizon=4,
        model_horizon_steps=2,
        windows=((24, 2), (26, 2)),
        covariates={"weather": load},
        issued_covariates={"weather": (23.0,) * len(load)} if as_issued else {},
        start_timestamp="2026-01-01",
        **_HOURLY,
    )

    result = ArtifactForecaster(model, algorithm_id="random_forest").predict(ctx)

    assert not result.fallback_triggered, result.fallback_reason
    # The trees map the (scaled) weather value straight to a load near it.
    assert all(20.0 < value <= 23.0 for value in result.point), result.point


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_darts_tide_inference_uses_checkpoint_precision(dtype: type) -> None:
    darts = pytest.importorskip("darts")
    pytest.importorskip("torch")
    from darts.dataprocessing.transformers import Scaler
    from darts.models import TiDEModel

    times = pd.date_range("2026-01-01", periods=10, freq="h")
    load = tuple(float(i) for i in range(len(times)))
    scaler = Scaler()
    train = scaler.fit_transform(
        darts.TimeSeries.from_times_and_values(
            times[:8], np.array(load[:8], dtype=dtype)
        )
    )
    model = TiDEModel(
        input_chunk_length=3,
        output_chunk_length=2,
        n_epochs=1,
        random_state=42,
        hidden_size=8,
        pl_trainer_kwargs=innova_m1.trainer_kwargs("cpu"),
    ).fit(train, verbose=False)
    expected = scaler.inverse_transform(model.predict(2, verbose=False)).values()
    ctx = ForecastContext(
        values=load,
        train_rows=8,
        horizon=2,
        model_horizon_steps=2,
        start_timestamp="2026-01-01",
        **_HOURLY,
    )

    result = ArtifactForecaster(model, algorithm_id="tide").predict(ctx)

    assert not result.fallback_triggered, result.fallback_reason
    assert result.point == pytest.approx(expected.ravel(), abs=1e-4)


def test_daily_ets_forecasts_without_an_intra_day_season() -> None:
    pytest.importorskip("statsmodels")
    ctx = ForecastContext(
        values=(1.0, 3.0, 2.0, 2.0, 99.0),
        train_rows=4,
        rows_per_day=1,
        horizon=1,
        resolution_minutes=1440,
        model_horizon_steps=1,
        params={"seasonal": "add", "seasonal_period": "day", "trend": "none"},
    )

    result = ExponentialSmoothingForecaster().predict(ctx)

    assert result.point == [2.0]
    assert result.effective_params["seasonal"] == "none"


def test_innova_reports_the_ecmwf_issue_time_when_every_icon_hour_is_late() -> None:
    day = pd.Timestamp("2025-01-15")
    gate = pd.Timestamp("2025-01-14 08:00")  # 09:00 CET on D-1
    ts = pd.date_range(gate - pd.Timedelta(hours=1), periods=innova_m1.H + 1, freq="h")
    frame = pd.DataFrame(
        {
            "ts_utc": ts,
            "DateTime_local": ts + pd.Timedelta(hours=1),
            "d2_issued_at": gate + pd.Timedelta(hours=1),
            **dict.fromkeys(innova_m1.CAL, 0.0),
            **{f"{kind}_{v}": 1.0 for kind in ("obs", "d2") for v in innova_m1.VARS},
        }
    )
    issued = gate - pd.Timedelta(hours=6)
    weather = pd.DataFrame(7.0, index=ts[1:], columns=innova_m1.VARS)
    runs = {day - pd.Timedelta(days=1): (issued, weather)}

    inputs = innova_m1.day_inputs(frame, day, runs, lookback_hours=1)

    assert inputs.issued_at == {"ec18": issued, "d2icon": issued}
    assert (inputs.covariates["d2icon"].loc[gate:, "temperature_2m"] == 7.0).all()
    # A run published after the gate now trips the leak check instead of NaT.
    inputs.issued_at["ec18"] = gate + pd.Timedelta(hours=1)
    with pytest.raises(innova_m1.GateLeakError, match="after the gate"):
        innova_m1.assert_gate_safe(inputs)
