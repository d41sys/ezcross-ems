"""Model parameters, lookback, auto tournament, backtest windows and catalog.

These defend the forecast-playground contract: user-set parameters must
change what a model does, the auto tournament must pick the candidate with
the lowest validation error, and the catalog must only offer runnable models.
"""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from ezcross_engine.forecasting import catalog, run_forecasting_workflow
from ezcross_engine.forecasting.backtest import historical_forecasts
from ezcross_engine.forecasting.forecasters import ForecastContext, ForecastResult
from ezcross_engine.forecasting.forecasters.quantile_gbm import QuantileGBMForecaster
from ezcross_engine.forecasting.forecasters.seasonal_naive import (
    SeasonalNaiveForecaster,
)
from ezcross_engine.forecasting.forecasters.statistical import (
    ExponentialSmoothingForecaster,
)
from ezcross_engine.forecasting.metrics import weighted_quantile_loss

_RPD = 24


def _weekly_series(days: int) -> list[float]:
    """Hourly series whose shape repeats weekly but differs day to day."""
    return [
        100.0 + 20.0 * ((i // _RPD) % 7) + 5.0 * math.sin(2 * math.pi * (i % _RPD) / _RPD)
        for i in range(days * _RPD)
    ]


def _ctx(values: list[float], *, validation_days: int = 2, **kwargs: object) -> ForecastContext:
    train_rows = len(values) - validation_days * _RPD
    return ForecastContext(
        values=tuple(values),
        train_rows=train_rows,
        rows_per_day=_RPD,
        horizon=validation_days * _RPD,
        resolution_minutes=60,
        model_horizon_steps=_RPD,
        **kwargs,  # type: ignore[arg-type]
    )


def _mae(values: list[float], point: list[float], train_rows: int) -> float:
    actual = values[train_rows:]
    return sum(abs(a - p) for a, p in zip(actual, point, strict=True)) / len(actual)


def _write_csv(path: Path, values: list[float]) -> None:
    start = datetime(2026, 1, 5)
    pd.DataFrame(
        {
            "timestamp": [(start + timedelta(hours=i)).isoformat() for i in range(len(values))],
            "load": values,
        }
    ).to_csv(path, index=False)


# --- parameter validation ----------------------------------------------------


def test_resolve_model_params_clamps_defaults_and_drops_unknown_keys() -> None:
    resolved = catalog.resolve_model_params(
        "quantile_gbm",
        {"n_estimators": 5, "learning_rate": "fast", "num_leaves": 9999, "bogus": 1},
    )
    assert resolved == {
        "n_estimators": 10,  # clamped to min
        "learning_rate": 0.05,  # invalid → default
        "num_leaves": 255,  # clamped to max
        "min_child_samples": 10,  # missing → default
    }
    assert catalog.resolve_model_params("ets", {"trend": "exp"})["trend"] == "add_damped"


def test_resolve_lookback_days_bounds_and_all_history() -> None:
    assert catalog.resolve_lookback_days("ets", 1000) == 365
    assert catalog.resolve_lookback_days("ets", 0) == 2
    assert catalog.resolve_lookback_days("ets", None) is None
    # Seasonal-naive has no fitted window.
    assert catalog.resolve_lookback_days("seasonal_naive", 14) is None


# --- seasonal naive ----------------------------------------------------------


def test_seasonal_naive_week_season_repeats_last_week() -> None:
    values = _weekly_series(21)
    daily = SeasonalNaiveForecaster().predict(_ctx(values, params={"season": "day"}))
    weekly = SeasonalNaiveForecaster().predict(_ctx(values, params={"season": "week"}))
    train_rows = len(values) - 2 * _RPD

    assert weekly.point != daily.point
    assert _mae(values, weekly.point, train_rows) == pytest.approx(0.0, abs=1e-3)
    assert _mae(values, daily.point, train_rows) > 1.0
    assert weekly.effective_params == {"season": "week"}


def test_seasonal_naive_blocks_never_see_their_own_actuals() -> None:
    """A 48-step block with a daily season must repeat the pre-origin day."""
    values = [float(i) for i in range(10 * _RPD)]
    ctx = ForecastContext(
        values=tuple(values),
        train_rows=8 * _RPD,
        rows_per_day=_RPD,
        horizon=2 * _RPD,
        resolution_minutes=60,
        model_horizon_steps=2 * _RPD,
    )
    point = SeasonalNaiveForecaster().predict(ctx).point
    last_train_day = values[7 * _RPD : 8 * _RPD]
    assert point == last_train_day + last_train_day


# --- LightGBM ----------------------------------------------------------------
#
# LightGBM runs in a spawned child: on macOS its wheel and PyTorch's each ship
# a libomp, and loading both into one process (other suites import torch)
# aborts it.


@pytest.fixture(scope="module")
def lgbm_process() -> Iterator[ProcessPoolExecutor]:
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        yield pool


def _gbm(pool: ProcessPoolExecutor, ctx: ForecastContext) -> ForecastResult:
    return pool.submit(QuantileGBMForecaster().predict, ctx).result()


def test_quantile_gbm_lookback_limits_training_rows(
    lgbm_process: ProcessPoolExecutor,
) -> None:
    values = _weekly_series(14)
    params = {"n_estimators": 10, "num_leaves": 4}
    full = _gbm(lgbm_process, _ctx(values, params=params))
    windowed = _gbm(lgbm_process, _ctx(values, params=params, lookback_rows=4 * _RPD))
    train_rows = len(values) - 2 * _RPD

    assert windowed.effective_params["training_rows"] == 4 * _RPD
    assert full.effective_params["training_rows"] == train_rows - 2 * _RPD
    assert windowed.point != full.point


def test_quantile_gbm_params_change_the_fit(lgbm_process: ProcessPoolExecutor) -> None:
    values = _weekly_series(10)
    small = _gbm(
        lgbm_process, _ctx(values, params={"n_estimators": 10, "learning_rate": 0.01})
    )
    large = _gbm(
        lgbm_process, _ctx(values, params={"n_estimators": 60, "learning_rate": 0.3})
    )
    train_rows = len(values) - 2 * _RPD
    assert small.effective_params["n_estimators"] == 10
    assert large.effective_params["learning_rate"] == 0.3
    # A barely-trained model stays near the training median; a stronger fit
    # tracks the series far better.
    assert _mae(values, large.point, train_rows) < _mae(values, small.point, train_rows)


def test_quantile_gbm_reports_fallback_when_history_is_too_short(
    lgbm_process: ProcessPoolExecutor,
) -> None:
    values = _weekly_series(5)
    result = _gbm(
        lgbm_process, _ctx(values, validation_days=2, lookback_rows=_RPD // 2)
    )
    assert result.fallback_triggered
    assert "seasonal-naive" in (result.fallback_reason or "")


# --- ETS ---------------------------------------------------------------------


def test_ets_runs_with_quantiles_and_params_change_output() -> None:
    values = _weekly_series(21)
    seasonal = ExponentialSmoothingForecaster().predict(
        _ctx(values, quantile_levels=(0.1, 0.5, 0.9), params={"seasonal": "add"})
    )
    flat = ExponentialSmoothingForecaster().predict(
        _ctx(values, params={"seasonal": "none", "trend": "none"})
    )
    assert len(seasonal.point) == 2 * _RPD
    assert all(math.isfinite(v) for v in seasonal.point)
    assert seasonal.quantiles is not None
    assert all(
        lo <= mid <= hi
        for lo, mid, hi in zip(
            seasonal.quantiles[0.1], seasonal.quantiles[0.5], seasonal.quantiles[0.9],
            strict=True,
        )
    )
    assert seasonal.point != flat.point


def test_ets_downgrades_multiplicative_season_on_non_positive_data() -> None:
    values = [v - 120.0 for v in _weekly_series(14)]  # crosses zero
    result = ExponentialSmoothingForecaster().predict(
        _ctx(values, params={"seasonal": "mul"})
    )
    assert result.effective_params["seasonal"] == "add"
    assert result.effective_params["adjustments"]


# --- auto tournament ---------------------------------------------------------


def test_auto_tournament_picks_lowest_error_candidate(
    tmp_path: Path, lgbm_process: ProcessPoolExecutor
) -> None:
    """Weekly-periodic data: week-season naive is exact, so it must win."""
    csv_path = tmp_path / "weekly.csv"
    _write_csv(csv_path, _weekly_series(21))

    result = lgbm_process.submit(
        run_forecasting_workflow,
        csv_path=csv_path,
        target_column="load",
        validation_days=2,
        algorithm_ids=["auto"],
        auto_candidates=["ets", "seasonal_naive", "quantile_gbm"],
        model_params={
            "seasonal_naive": {"season": "week"},
            "quantile_gbm": {"n_estimators": 20},
        },
        kpi_ids=["rmse", "mae"],
        primary_metric="rmse",
    ).result()

    report = result["model_selection_report"]
    scores = {c["model_id"]: c["score"] for c in report["candidates"]}
    assert set(scores) == {"ets", "seasonal_naive", "quantile_gbm"}
    assert report["winner"] == "seasonal_naive" == min(scores, key=scores.get)
    assert scores["seasonal_naive"] == pytest.approx(0.0, abs=1e-3)
    assert result["effective_config"]["chosen_model_id"] == "seasonal_naive"
    assert result["effective_config"]["model_params"] == {"season": "week"}
    assert result["metrics"]["rmse"] == scores["seasonal_naive"]


def test_auto_tournament_prefers_trend_model_on_ramp(tmp_path: Path) -> None:
    """A pure ramp: day-ago naive lags by 24 steps, trended ETS extrapolates."""
    csv_path = tmp_path / "ramp.csv"
    _write_csv(csv_path, [10.0 + 0.5 * i for i in range(12 * _RPD)])

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=2,
        algorithm_ids=["auto"],
        auto_candidates=["seasonal_naive", "ets"],
        model_params={"ets": {"trend": "add", "seasonal": "none"}},
        kpi_ids=["mae"],
        primary_metric="mae",
    )

    report = result["model_selection_report"]
    assert report["primary_metric"] == "mae"
    assert report["winner"] == "ets"
    ranked = sorted(report["candidates"], key=lambda c: c["rank"])
    assert [c["model_id"] for c in ranked] == ["ets", "seasonal_naive"]
    assert ranked[0]["score"] < ranked[1]["score"]


def test_explicit_pretrained_without_artifact_records_fallback(tmp_path: Path) -> None:
    csv_path = tmp_path / "weekly.csv"
    _write_csv(csv_path, _weekly_series(10))
    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=1,
        algorithm_ids=["tide"],
        kpi_ids=["mae"],
    )
    config = result["effective_config"]
    assert config["requested_model_id"] == "tide"
    assert config["chosen_model_id"] == "seasonal_naive"
    assert "tide" in config["fallback_reason"]


# --- backtest windows ----------------------------------------------------------


def test_backtest_windows_produce_exactly_n_trailing_folds() -> None:
    values = _weekly_series(14)
    backtest = historical_forecasts(
        forecaster=SeasonalNaiveForecaster(),
        values=values,
        rows_per_day=_RPD,
        resolution_minutes=60,
        horizon=_RPD,
        stride=12,
        windows=3,
    )
    origins = [fold["originIndex"] for fold in backtest["perFold"]]
    assert backtest["folds"] == 3
    assert origins == [len(values) - _RPD - 24, len(values) - _RPD - 12, len(values) - _RPD]
    assert all(fold["steps"] == _RPD for fold in backtest["perFold"])


def test_workflow_backtest_uses_hour_stride_and_windows(tmp_path: Path) -> None:
    csv_path = tmp_path / "weekly.csv"
    _write_csv(csv_path, _weekly_series(10))
    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=1,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
        forecast_horizon_hours=24,
        backtest={"windows": 4, "stride_hours": 6, "horizon_hours": 24},
    )
    assert result["backtest"]["folds"] == 4
    assert result["effective_config"]["backtest"]["stride_rows"] == 6


# --- metrics -----------------------------------------------------------------


def test_weighted_quantile_loss_scales_pinball_by_actual_mass() -> None:
    actual = [10.0, 10.0]
    assert weighted_quantile_loss(actual, {0.5: [10.0, 10.0]}) == 0.0
    # Median off by 2 on each step: pinball 1 per step → 2*2/20.
    assert weighted_quantile_loss(actual, {0.5: [12.0, 12.0]}) == pytest.approx(0.2)


# --- catalog -----------------------------------------------------------------


def _write_manifest(root: Path, *, algorithm_id: str, target_role: str) -> None:
    model_dir = root / f"{algorithm_id}-{target_role}"
    model_dir.mkdir(parents=True)
    artifact = b"not-a-real-model"
    (model_dir / "model.pkl").write_bytes(artifact)
    (model_dir / "model.json").write_text(
        json.dumps(
            {
                "model_id": f"{algorithm_id}-{target_role}",
                "model_name": f"{algorithm_id} test",
                "model_version": 1,
                "algorithm_id": algorithm_id,
                "target_role": target_role,
                "created_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                "artifact": "model.pkl",
                "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
                "training_config": {
                    "input_chunk_length": 168,
                    "output_chunk_length": 24,
                    "trained_resolution_minutes": 60,
                },
            }
        )
    )


def test_catalog_marks_pretrained_unavailable_without_artifact(tmp_path: Path) -> None:
    payload = catalog.model_catalog("electric_demand", model_dir=tmp_path)
    models = {m["id"]: m for m in payload["models"]}

    assert payload["models"][0]["id"] == "auto"
    assert payload["engines"][0]["id"] == "ezcross"
    assert "arima" not in models
    for pretrained in ("tide", "lstm", "gru", "xgboost"):
        assert models[pretrained]["available"] is False
        assert "artifact" in models[pretrained]["unavailable_reason"]
        assert pretrained not in payload["auto"]["candidates"]
    assert models["seasonal_naive"]["available"] is True
    assert "seasonal_naive" in payload["auto"]["candidates"]
    season = models["seasonal_naive"]["params"][0]
    assert season["type"] == "select"
    assert {o["value"] for o in season["options"]} == {"day", "week"}


def test_catalog_pretrained_requires_matching_role_and_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_manifest(tmp_path, algorithm_id="tide", target_role="load")
    _write_manifest(tmp_path, algorithm_id="lstm", target_role="load")
    monkeypatch.setattr(catalog, "_missing_runtime", lambda spec: [])

    demand = {m["id"]: m for m in catalog.model_catalog("electric_demand", model_dir=tmp_path)["models"]}
    pv = {m["id"]: m for m in catalog.model_catalog("pv_generation", model_dir=tmp_path)["models"]}

    assert demand["tide"]["available"] is True
    # An installed artifact's trained window is the floor; TiDE may read more history.
    assert demand["tide"]["lookback"] == {
        "default_days": 7, "min_days": 7, "max_days": 365, "editable": True,
    }
    assert demand["lstm"]["lookback"] == {
        "default_days": 7, "min_days": 7, "max_days": 7, "editable": False,
    }
    assert pv["tide"]["available"] is False

    monkeypatch.setattr(catalog, "_missing_runtime", lambda spec: ["darts"])
    blocked = {m["id"]: m for m in catalog.model_catalog("electric_demand", model_dir=tmp_path)["models"]}
    assert blocked["tide"]["available"] is False
    assert "darts" in blocked["tide"]["unavailable_reason"]


def test_data_end_makes_the_test_range_the_validation_window(tmp_path: Path) -> None:
    """A test range in the middle of the data: later rows are dropped, the range is what gets scored."""
    csv_path = tmp_path / "weekly.csv"
    _write_csv(csv_path, _weekly_series(21))  # 2026-01-05 .. 2026-01-25

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="load",
        validation_days=2,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
        data_end="2026-01-15",  # test = 13 and 14 January
    )

    stamps = [row["timestamp"] for row in result["forecastRows"]]
    assert stamps[0].startswith("2026-01-13T00:00")
    assert stamps[-1].startswith("2026-01-14T23:00")
