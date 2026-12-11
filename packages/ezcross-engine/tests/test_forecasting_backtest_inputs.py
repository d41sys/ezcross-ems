from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from ezcross_engine.forecasting import run_forecasting_workflow
from ezcross_engine.forecasting.backtest import historical_forecasts
from ezcross_engine.forecasting.catalog import (
    resolve_lookback_days,
    resolve_model_params,
)
from ezcross_engine.forecasting.forecasters import (
    BASELINE_REGISTRY,
    ForecastContext,
    ForecastResult,
    SeasonalNaiveForecaster,
)


def test_backtest_fold_issues_once_even_when_longer_than_model_horizon() -> None:
    report = historical_forecasts(
        forecaster=SeasonalNaiveForecaster(),
        values=[0.0, 0.0, 100.0, 100.0, 100.0, 100.0],
        rows_per_day=2,
        resolution_minutes=720,
        start=2,
        horizon=4,
        stride=4,
        model_horizon_steps=2,
    )

    (fold,) = report["perFold"]
    # The entire forecast must repeat the only day observed at issue time.
    assert fold["steps"] == 4
    assert fold["metrics"]["mae"] == 100.0


def test_backtest_origin_requires_history() -> None:
    with pytest.raises(ValueError, match="positive.*history"):
        historical_forecasts(
            forecaster=SeasonalNaiveForecaster(),
            values=[1.0],
            rows_per_day=24,
            resolution_minutes=60,
            start=0,
            horizon=1,
            stride=1,
        )


class _TemperatureForecast:
    name = "seasonal_naive"
    supports_quantiles = False

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        return ForecastResult(
            point=[
                2 * value
                for origin, steps in ctx.blocks()
                for value in ctx.window_covariates(origin)["temperature"][
                    origin : origin + steps
                ]
            ]
        )


def _weather_csv(path: Path, *, gap: bool = False) -> Path:
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=72, freq="h"),
            "load": 20.0,
            "temperature": 10.0,
            "temperature_issued": 12.0,
        }
    )
    if gap:
        frame.loc[24, "temperature_issued"] = float("nan")
    frame.to_csv(path, index=False)
    return path


def test_workflow_backtest_uses_weather_available_at_issue_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BASELINE_REGISTRY, "seasonal_naive", _TemperatureForecast)
    report = run_forecasting_workflow(
        csv_path=_weather_csv(tmp_path / "weather.csv"),
        target_column="load",
        validation_days=1,
        forecast_horizon_steps=2,
        covariate_columns=["temperature"],
        issued_covariates={
            "temperature": {"column": "temperature_issued", "lead_hours": 2}
        },
        backtest={"horizon": 3, "windows": 1},
    )

    # The observations would predict 20 exactly; the published forecast predicts 24.
    assert report["backtest"]["aggregate"]["mae"]["mean"] == 4.0


def test_backtest_rejects_weather_unavailable_at_earlier_issue(tmp_path: Path) -> None:
    with pytest.raises(
        ValueError, match=r"(?i)backtest.*temperature|temperature.*backtest"
    ):
        run_forecasting_workflow(
            csv_path=_weather_csv(tmp_path / "weather.csv"),
            target_column="load",
            validation_days=1,
            forecast_horizon_steps=2,
            covariate_columns=["temperature"],
            issued_covariates={
                "temperature": {"column": "temperature_issued", "lead_hours": 1.0}
            },
            backtest={"horizon": 3, "stride": 100, "start": 24},
        )


def test_backtest_skips_folds_without_issued_weather(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BASELINE_REGISTRY, "seasonal_naive", _TemperatureForecast)
    # Published forecasts exist only for the test day, as uploads usually have.
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=24 * 6, freq="h"),
            "load": 20.0,
            "temperature": 10.0,
            "temperature_issued": float("nan"),
        }
    )
    frame.loc[24 * 5 :, "temperature_issued"] = 12.0
    frame.to_csv(tmp_path / "weather.csv", index=False)

    report = run_forecasting_workflow(
        csv_path=tmp_path / "weather.csv",
        target_column="load",
        validation_days=1,
        forecast_horizon_hours=24,
        covariate_columns=["temperature"],
        issued_covariates={
            "temperature": {"column": "temperature_issued", "lead_hours": 48}
        },
        backtest={"windows": 3, "horizon_hours": 24, "stride_hours": 24},
    )

    backtest = report["backtest"]
    # Only the test-day fold has a published forecast; the other two are skipped.
    assert backtest["folds"] == 1
    assert backtest["truncated"] is True
    assert backtest["perFold"][0]["originIndex"] == 24 * 5
    # Scored on the published 12 (predicts 24), not the observed 10 (predicts 20).
    assert backtest["aggregate"]["mae"]["mean"] == 4.0


def test_backtest_without_covered_folds_reports_none(tmp_path: Path) -> None:
    report = run_forecasting_workflow(
        csv_path=_weather_csv(tmp_path / "weather.csv", gap=True),
        target_column="load",
        validation_days=1,
        forecast_horizon_steps=2,
        covariate_columns=["temperature"],
        issued_covariates={
            "temperature": {"column": "temperature_issued", "lead_hours": 2.0}
        },
        backtest={"horizon": 3, "stride": 100, "start": 24},
    )

    # The only fold lacks a published forecast: no score, but the run survives.
    assert report["backtest"]["folds"] == 0
    assert report["backtest"]["truncated"] is True
    assert report["backtest"]["aggregate"] == {}


def test_mixed_iso_precision_keeps_both_fall_back_hours(tmp_path: Path) -> None:
    stamps = pd.date_range(
        "2024-10-25", "2024-10-28", freq="h", inclusive="left", tz="Europe/Amsterdam"
    )
    times = [stamp.isoformat() for stamp in stamps]
    times[times.index("2024-10-27T02:00:00+01:00")] = "2024-10-27T02:00+01:00"
    path = tmp_path / "fall-back.csv"
    pd.DataFrame({"timestamp": times, "load": 42.0}).to_csv(path, index=False)

    report = run_forecasting_workflow(
        csv_path=path,
        target_column="load",
        timezone="Europe/Amsterdam",
        validation_days=1,
        forecast_horizon_steps=25,
    )

    assert [row["timestamp"] for row in report["forecastRows"] if row["hour"] == 2] == [
        "2024-10-27T02:00:00+02:00",
        "2024-10-27T02:00:00+01:00",
    ]
    assert report["split"]["validationRows"] == 25


def test_duplicate_observations_do_not_change_inferred_cadence(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=288, freq="15min"),
            "load": 5.0,
        }
    )
    path = tmp_path / "duplicates.csv"
    pd.concat([frame, frame]).to_csv(path, index=False)

    report = run_forecasting_workflow(
        csv_path=path, target_column="load", validation_days=1, forecast_horizon_steps=2
    )

    assert report["forecastConfig"]["resolutionMinutes"] == 15
    assert report["split"]["validationRows"] == 96


def test_nonfinite_csv_target_and_baseline_do_not_reach_json(tmp_path: Path) -> None:
    path = tmp_path / "infinity.csv"
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=72, freq="h"),
            "load": 20.0,
            "Nominatie": 19.0,
        }
    )
    frame.loc[71, "load"] = float("inf")
    frame.loc[70, "Nominatie"] = float("-inf")
    frame.to_csv(path, index=False)

    report = run_forecasting_workflow(
        csv_path=path,
        target_column="load",
        validation_days=1,
        forecast_horizon_steps=2,
    )

    last = report["forecastRows"][-1]
    assert last["timestamp"] == "2026-01-03T22:00:00"
    assert "baseline" not in last
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("missing", [False, True])
def test_role_workflow_aligns_supplemental_numeric_covariate(
    tmp_path: Path, missing: bool
) -> None:
    stamps = pd.date_range("2026-01-01", periods=72, freq="h")
    load, weather = tmp_path / "load.csv", tmp_path / "weather.csv"
    pd.DataFrame({"timestamp": stamps, "load": 20.0}).to_csv(load, index=False)
    pd.DataFrame(
        {
            "timestamp": [stamps[0] - pd.Timedelta(hours=1), *stamps],
            "temperature": [
                "outside target grid",
                *([12.0] * 71),
                None if missing else 12.0,
            ],
        }
    ).to_csv(weather, index=False)

    def run() -> dict[str, Any]:
        return run_forecasting_workflow(
            csv_path=weather,
            covariate_columns=["temperature"],
            time_series_inputs=[
                dict(
                    role="load",
                    csv_path=load,
                    time_column="timestamp",
                    value_column="load",
                )
            ],
            validation_days=1,
        )

    if missing:
        with pytest.raises(ValueError, match="temperature.*cannot align"):
            run()
    else:
        assert run()["forecastRows"][-1]["temperature"] == 12.0


def test_invalid_catalog_parameters_take_defaults() -> None:
    assert resolve_model_params("seasonal_naive", {"season": []})["season"] == "day"
    assert (
        resolve_model_params("quantile_gbm", {"n_estimators": 10**500})["n_estimators"]
        == 200
    )
    assert resolve_lookback_days("ets", "inf") == 28
