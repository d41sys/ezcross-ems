from ezcross_engine.forecasting import generate_lstm_demo_forecast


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
