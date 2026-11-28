"""Issue windows and computed calendar covariates.

A forecast for test day D is issued a fixed lead before D (40 h horizon →
09:00 on D-1) from observations before that time only, and scored on D only.
"""

from __future__ import annotations

import math
import multiprocessing
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from ezcross_engine.forecasting import run_forecasting_workflow
from ezcross_engine.forecasting.calendar_features import calendar_covariates
from ezcross_engine.forecasting.forecasters import ForecastContext
from ezcross_engine.forecasting.forecasters.seasonal_naive import SeasonalNaiveForecaster
from ezcross_engine.forecasting.metrics import point_metrics, probabilistic_metrics

_START = datetime(2026, 1, 5)  # a Monday


def _load(i: int, rows_per_hour: int = 1) -> float:
    hour = i / rows_per_hour
    return 100.0 + 15.0 * math.sin(2 * math.pi * (hour % 24) / 24) + 7.0 * math.sin(i * 1.7) + hour / 24


def _write_csv(path: Path, *, days: int, rows_per_hour: int = 1) -> None:
    step = timedelta(minutes=60 // rows_per_hour)
    rows = days * 24 * rows_per_hour
    pd.DataFrame(
        {
            "timestamp": [(_START + step * i).isoformat() for i in range(rows)],
            "load": [_load(i, rows_per_hour) for i in range(rows)],
        }
    ).to_csv(path, index=False)


def test_40h_horizon_is_issued_at_0900_the_day_before_and_scored_on_the_day_only(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "hourly.csv"
    _write_csv(csv_path, days=14)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=3,
        forecast_horizon_hours=40,
        algorithm_ids=["seasonal_naive"],
        quantile_levels=[0.1, 0.5, 0.9],
        kpi_ids=["mae", "rmse", "smape", "wql", "pinball", "crps"],
        data_end="2026-01-15",  # test days 12, 13 and 14 January
    )

    windows = result["forecastWindows"]
    assert [w["day"] for w in windows] == ["2026-01-12", "2026-01-13", "2026-01-14"]
    for window in windows:
        day = datetime.fromisoformat(window["day"])
        rows = window["rows"]
        assert window["issued_at"] == (day - timedelta(hours=15)).isoformat()
        assert window["horizon_hours"] == 40
        assert len(rows) == 40
        assert rows[0]["timestamp"] == window["issued_at"]
        # 15 lead rows on D-1 and the D+1 00:00 tail are shown but not scored.
        assert [r["scored"] for r in rows] == [False] * 15 + [True] * 24 + [False]
        assert all(r["timestamp"].startswith(window["day"]) for r in rows if r["scored"])
    assert windows[-1]["rows"][-1]["actual"] is None  # past the test range end

    stamps = [row["timestamp"] for row in result["forecastRows"]]
    assert len(stamps) == len(set(stamps)) == 72
    scored = [r for w in windows for r in w["rows"] if r["scored"]]
    assert stamps == [r["timestamp"] for r in scored]
    assert [r["forecasted"] for r in result["forecastRows"]] == [r["forecasted"] for r in scored]

    actual = [r["actual"] for r in result["forecastRows"]]
    point = [r["forecasted"] for r in result["forecastRows"]]
    bands = {
        level: [r["quantiles"][key] for r in result["forecastRows"]]
        for level, key in ((0.1, "0.1"), (0.5, "0.5"), (0.9, "0.9"))
    }
    expected = {**point_metrics(actual, point), **probabilistic_metrics(actual, bands)}
    assert result["metrics"] == {key: expected[key] for key in result["metrics"]}
    every_row = [r for w in windows for r in w["rows"] if r["actual"] is not None]
    assert result["metrics"]["mae"] != point_metrics(
        [r["actual"] for r in every_row], [r["forecasted"] for r in every_row]
    )["mae"]

    config = result["effective_config"]
    assert config["horizon_hours"] == 40
    assert config["issue_lead_hours"] == 15


def test_seasonal_naive_issued_at_0900_never_uses_later_observations() -> None:
    # values[i] == i, so every forecast value names the row it was copied from.
    values = tuple(float(i) for i in range(10 * 24))
    origin = 8 * 24 - 15  # 09:00 the day before day 8
    ctx = ForecastContext(
        values=values,
        train_rows=origin,
        rows_per_day=24,
        horizon=40,
        resolution_minutes=60,
        model_horizon_steps=40,
        windows=((origin, 40),),
    )

    point = SeasonalNaiveForecaster().predict(ctx).point

    assert max(point) < origin
    # 00:00-08:00 on day 8 repeat day 7; 09:00 onwards repeats day 6, not the unseen day-7 values.
    assert point[15] == float(7 * 24)
    assert point[24] == float(6 * 24 + 9)


def test_quarter_hour_data_forecasts_160_steps_per_40h_window(tmp_path: Path) -> None:
    csv_path = tmp_path / "quarter.csv"
    _write_csv(csv_path, days=6, rows_per_hour=4)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=2,
        forecast_horizon_hours=40,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )

    windows = result["forecastWindows"]
    assert len(windows) == 2
    assert windows[0]["issued_at"] == "2026-01-08T09:00:00"
    for window in windows:
        assert len(window["rows"]) == 160
        assert [r["scored"] for r in window["rows"]] == [False] * 60 + [True] * 96 + [False] * 4
    assert len(result["forecastRows"]) == 192
    assert result["effective_config"]["issue_lead_hours"] == 15


def test_calendar_covariates_follow_the_clock_and_the_sun() -> None:
    stamps = pd.to_datetime(["2025-04-26 00:00", "2025-06-21 13:00", "2025-06-21 23:00", "2025-12-25 12:00"])
    arrays, _ = calendar_covariates(stamps, ["hour", "weekday", "holiday", "solar_elevation"])

    assert arrays["hour"] == (0.0, 13.0, 23.0, 12.0)
    assert arrays["weekday"] == (5.0, 5.0, 5.0, 3.0)  # Saturday, Saturday, Saturday, Thursday
    assert arrays["holiday"] == (1.0, 0.0, 0.0, 1.0)  # King's Day (27 Apr is a Sunday), Christmas
    noon_summer, night, noon_winter = (arrays["solar_elevation"][i] for i in (1, 2, 3))
    assert noon_summer == pytest.approx(61.5, abs=1.0)  # 90 - 51.44 + 23.44 at CEST solar noon
    assert night < 0
    assert noon_winter == pytest.approx(15.0, abs=1.0)


# LightGBM runs in a spawned child: on macOS its wheel and PyTorch's each ship
# a libomp, and loading both into one process aborts it.


@pytest.fixture(scope="module")
def lgbm_process() -> Iterator[ProcessPoolExecutor]:
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        yield pool


def test_computed_calendar_covariates_reach_quantile_gbm(
    tmp_path: Path, lgbm_process: ProcessPoolExecutor
) -> None:
    csv_path = tmp_path / "hourly.csv"
    _write_csv(csv_path, days=21)
    calendar = ["hour", "weekday", "holiday", "solar_elevation"]
    common = {
        "csv_path": csv_path,
        "target_column": "load",
        "validation_days": 2,
        "forecast_horizon_hours": 40,
        "algorithm_ids": ["quantile_gbm"],
        "model_params": {"quantile_gbm": {"n_estimators": 30}},
        "kpi_ids": ["mae"],
    }

    with_calendar = lgbm_process.submit(
        run_forecasting_workflow, covariate_columns=calendar, **common
    ).result()
    without = lgbm_process.submit(run_forecasting_workflow, **common).result()

    assert with_calendar["effective_config"]["computed_covariates"] == calendar
    assert with_calendar["forecastConfig"]["covariateColumns"] == calendar
    assert with_calendar["effective_config"]["fallback_reason"] is None
    first = with_calendar["forecastRows"][0]
    assert (first["hour"], first["weekday"]) == (0, 5)  # 2026-01-24 00:00, a Saturday
    assert [r["forecasted"] for r in with_calendar["forecastRows"]] != [
        r["forecasted"] for r in without["forecastRows"]
    ]
