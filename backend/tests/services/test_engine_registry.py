from app.services.engine_registry import list_algorithms


def test_forecasting_algorithms_include_lstm_and_tide() -> None:
    algorithms = list_algorithms(engine_id="ezcross", service="forecasting")
    ids = [algorithm.id for algorithm in algorithms]

    assert "lstm" in ids
    assert "tide" in ids

    by_id = {a.id: a for a in algorithms}
    assert by_id["lstm"].name == "LSTM Forecasting"
    assert "demo" in by_id["lstm"].description.lower()
    assert by_id["tide"].name == "TiDE Forecasting"
    assert "day-ahead" in by_id["tide"].description.lower()


def test_optimisation_filter_excludes_lstm_demo() -> None:
    algorithms = list_algorithms(engine_id="ezcross", service="optimisation")

    assert "lstm" not in {algorithm.id for algorithm in algorithms}


def test_optimisation_algorithms_include_ai_dispatch() -> None:
    algorithms = list_algorithms(engine_id="ezcross", service="optimisation")
    algorithm_by_id = {algorithm.id: algorithm for algorithm in algorithms}

    assert "ai_dispatch" in algorithm_by_id
    assert algorithm_by_id["ai_dispatch"].name == "AI Dispatch"


def test_optimisation_algorithms_include_day_ahead_aggregator() -> None:
    algorithms = list_algorithms(engine_id="ezcross", service="optimisation")
    algorithm_by_id = {algorithm.id: algorithm for algorithm in algorithms}

    assert "day_ahead_aggregator" in algorithm_by_id
    assert algorithm_by_id["day_ahead_aggregator"].name == "Day-Ahead Aggregator"
    assert "bilevel" in algorithm_by_id["day_ahead_aggregator"].description.lower()
