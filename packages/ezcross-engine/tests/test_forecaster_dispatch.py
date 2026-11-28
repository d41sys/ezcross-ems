"""Forecaster dispatch + probabilistic output contract.

Covers the gap closed in the forecasting overhaul: a selected model artifact
is used for inference (or gracefully falls back), and quantile output is
additive — point-only runs are byte-compatible with the legacy contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from ezcross_engine.forecasting import build_forecaster, run_forecasting_workflow
from ezcross_engine.forecasting.forecasters import (
    ArtifactForecaster,
    SeasonalNaiveForecaster,
)
from ezcross_engine.forecasting.metrics import pinball_loss


@dataclass
class _FakeLoadedModel:
    artifact: Any
    manifest: Any = None


class _PredictableArtifact:
    def predict(self, **_: object) -> object:  # pragma: no cover - shape only
        raise NotImplementedError


def _write_hourly_csv(path: Path, *, days: int = 5) -> None:
    start = datetime(2026, 1, 1)
    rows = [
        {
            "DateTime": (start + timedelta(hours=i)).isoformat(),
            "Realisatie [kWh]": 100.0 + (i // 24) * 10.0 + (i % 24),
            "temperature_2m": 5.0 + (i % 24) / 10.0,
        }
        for i in range(days * 24)
    ]
    pd.DataFrame(rows).to_csv(path, index=False)


def test_build_forecaster_uses_artifact_when_predictable() -> None:
    """A model exposing predict() is wrapped for real inference."""
    forecaster = build_forecaster(
        "tide", loaded_model=_FakeLoadedModel(_PredictableArtifact())
    )
    assert isinstance(forecaster, ArtifactForecaster)
    assert forecaster.name == "tide"


def test_build_forecaster_falls_back_for_non_predictable_artifact() -> None:
    """A metadata-only artifact (e.g. a dict) falls back to the baseline."""
    forecaster = build_forecaster(
        "tide", loaded_model=_FakeLoadedModel({"loaded": True})
    )
    assert isinstance(forecaster, SeasonalNaiveForecaster)


def test_unknown_algorithm_without_model_uses_seasonal_naive() -> None:
    assert isinstance(build_forecaster("lstm"), SeasonalNaiveForecaster)


def test_quantile_levels_produce_monotonic_bands(tmp_path: Path) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=5)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        covariate_columns=["temperature_2m"],
        validation_days=2,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae", "pinball", "coverage"],
        quantile_levels=[0.1, 0.5, 0.9],
    )

    first = result["forecastRows"][0]
    # Bands must not cross and p50 must equal the point forecast.
    assert first["p10"] <= first["p50"] <= first["p90"]
    assert first["p50"] == first["forecasted"]
    assert set(result["forecastConfig"]["quantileLevels"]) == {0.1, 0.5, 0.9}
    assert result["forecastRows"][0]["quantiles"]["0.5"] == first["p50"]
    # chartData carries the band so the existing chart can render it.
    assert "p10" in result["chartData"][0] and "p90" in result["chartData"][0]
    # Probabilistic KPIs are selectable and only appear when requested.
    assert "pinball" in result["metrics"]
    assert "coverage" in result["metrics"]


def test_point_only_run_omits_band_keys(tmp_path: Path) -> None:
    """Without quantile_levels the output is the legacy point-only shape."""
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=5)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        validation_days=2,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae", "rmse", "mape", "r2"],
    )

    assert "p10" not in result["forecastRows"][0]
    assert "quantiles" not in result["forecastRows"][0]
    assert result["forecastConfig"]["quantileLevels"] == []
    assert set(result["metrics"]) == {"mae", "rmse", "mape", "r2"}


def test_pinball_loss_is_zero_for_perfect_median() -> None:
    actual = [10.0, 20.0, 30.0]
    quantiles = {0.5: [10.0, 20.0, 30.0]}
    assert pinball_loss(actual, quantiles) == 0.0


def test_backtest_produces_per_fold_and_aggregate_metrics(tmp_path: Path) -> None:
    csv_path = tmp_path / "forecast.csv"
    _write_hourly_csv(csv_path, days=6)

    result = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        validation_days=1,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
        backtest={"horizon": 24, "stride": 24},
    )

    backtest = result["backtest"]
    assert backtest["mode"] == "expanding"
    assert backtest["folds"] == len(backtest["perFold"]) >= 2
    # Each fold scores an independent origin.
    assert all("mae" in fold["metrics"] for fold in backtest["perFold"])
    assert "mae" in backtest["aggregate"]
    assert {"mean", "std"} <= set(backtest["aggregate"]["mae"])
    # Backtest is opt-in: absent unless requested.
    point_only = run_forecasting_workflow(
        csv_path=csv_path,
        target_column="Realisatie [kWh]",
        validation_days=1,
        algorithm_ids=["seasonal_naive"],
        kpi_ids=["mae"],
    )
    assert "backtest" not in point_only
