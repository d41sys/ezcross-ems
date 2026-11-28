from __future__ import annotations

import pytest

from ezcross_engine.forecasting.metrics import baseline_comparison


def test_rows_without_a_baseline_are_left_out_of_both_scores() -> None:
    actual = [10.0, 10.0, 10.0, 10.0]
    model = [11.0, 11.0, 50.0, 11.0]
    baseline = [12.0, 12.0, None, 12.0]

    result = baseline_comparison(actual, model, baseline, block_rows=2)

    assert result is not None
    assert result["rows"] == 3
    assert result["model"]["mae"] == pytest.approx(1.0)
    assert result["baseline"]["mae"] == pytest.approx(2.0)
    assert result["mae_delta"] == pytest.approx(-1.0)


def test_no_baseline_values_returns_none() -> None:
    result = baseline_comparison([1.0, 2.0], [1.0, 2.0], [None, None], block_rows=1)
    assert result is None


def test_mixed_wins_and_losses_are_not_significant() -> None:
    # The model wins the first week and loses the second.
    week = 168
    actual = [100.0] * (2 * week)
    model = [100.5] * week + [103.0] * week
    baseline = [101.0] * (2 * week)

    result = baseline_comparison(actual, model, baseline, block_rows=week)

    assert result is not None
    assert result["mae_delta"] == pytest.approx(0.75)
    low, high = result["mae_delta_ci95"]
    assert low < 0 < high
    assert result["significant"] is False


def test_same_seed_gives_the_same_interval() -> None:
    actual = [float(i % 24) for i in range(24 * 14)]
    model = [value + (1.0 if i % 5 else -2.0) for i, value in enumerate(actual)]
    baseline = [value + 1.5 for value in actual]

    first = baseline_comparison(actual, model, baseline, block_rows=168)
    second = baseline_comparison(actual, model, baseline, block_rows=168)

    assert first is not None and second is not None
    assert first["mae_delta_ci95"] == second["mae_delta_ci95"]
