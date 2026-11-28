from ezcross_engine.forecasting import generate_lstm_demo_forecast
from ezcross_engine.registry import list_algorithms


def test_generate_lstm_demo_forecast_returns_chart_ready_series() -> None:
    result = generate_lstm_demo_forecast(kpi_ids=["rmse", "mae", "r2", "mape"])

    assert result["perAlgorithm"]["lstm"]["status"] == "completed"
    assert result["perAlgorithm"]["lstm"]["model"] == "lstm-demo-v1"
    assert len(result["chartData"]) == 96
    assert set(result["chartData"][0]) == {"t", "forecasted", "actual"}
    assert result["metrics"]["rmse"] > 0
    assert result["metrics"]["mae"] > 0
    assert 0 <= result["metrics"]["r2"] <= 1
    assert result["metrics"]["mape"] > 0


def test_generate_lstm_demo_forecast_filters_metrics_to_requested_kpis() -> None:
    result = generate_lstm_demo_forecast(kpi_ids=["rmse"])

    assert set(result["metrics"]) == {"rmse"}
    assert set(result["perAlgorithm"]["lstm"]["kpis"]) == {"rmse"}


def test_generate_lstm_demo_forecast_reports_target_and_covariates() -> None:
    result = generate_lstm_demo_forecast(
        kpi_ids=["rmse"],
        target_column="load_kw",
        covariate_columns=["temperature_c", "hour", "weekday"],
    )

    assert result["forecastConfig"] == {
        "targetColumn": "load_kw",
        "covariateColumns": ["temperature_c", "hour", "weekday"],
    }
    assert result["perAlgorithm"]["lstm"]["targetColumn"] == "load_kw"
    assert result["perAlgorithm"]["lstm"]["covariateColumns"] == [
        "temperature_c",
        "hour",
        "weekday",
    ]
    assert "load_kw" in result["rawOutput"]


def test_registry_lists_forecasting_algorithms() -> None:
    forecasting_algorithms = list_algorithms(
        engine_id="ezcross",
        service="forecasting",
    )
    optimisation_algorithms = list_algorithms(
        engine_id="ezcross",
        service="optimisation",
    )

    forecasting_ids = [algorithm.id for algorithm in forecasting_algorithms]
    assert "lstm" in forecasting_ids
    # Registry expanded with TiDE, GRU, XGBoost forecasting algorithms
    assert "tide" in forecasting_ids
    assert "gru" in forecasting_ids
    assert "xgboost" in forecasting_ids
    # Forecasting algorithms must not appear in optimisation
    assert "lstm" not in {algorithm.id for algorithm in optimisation_algorithms}
