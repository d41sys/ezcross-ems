"""Service-layer unit tests for forecast_verification_service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.experiment import Experiment
from app.models.forecast_actual import ForecastActual
from app.schemas.forecast_verification import (
    CoverageBacktestRequest,
    DieboldMarianoRequest,
)
from app.services.forecast_verification_service import (
    ForecastVerificationNotFoundError,
    ForecastVerificationValidationError,
    run_coverage_backtest_service,
    run_diebold_mariano_service,
)


def _mock_db_execute_sequence(*results: object) -> AsyncMock:
    db = AsyncMock()
    side_effects = []
    for item in results:
        res = MagicMock()
        if isinstance(item, list):
            scalars = MagicMock()
            scalars.all.return_value = item
            res.scalars.return_value = scalars
        else:
            res.scalar_one_or_none.return_value = item
        side_effects.append(res)
    db.execute = AsyncMock(side_effect=side_effects)
    return db


@pytest.mark.asyncio
async def test_coverage_backtest_service_hydrates_experiment_forecast_windows() -> None:
    exp = MagicMock(spec=Experiment)
    exp.id = 42
    exp.created_by = 7
    exp.results = {
        "forecastWindows": [
            {
                "day": "2026-06-01",
                "rows": [
                    {
                        "timestamp": "2026-06-01T00:00:00Z",
                        "actual": 10.0,
                        "p10": 8.0,
                        "p90": 12.0,
                        "scored": True,
                    },
                    {
                        "timestamp": "2026-06-01T01:00:00Z",
                        "actual": 11.0,
                        "p10": 9.0,
                        "p90": 13.0,
                        "scored": True,
                    },
                    {
                        "timestamp": "2026-06-01T02:00:00Z",
                        "actual": 15.0,
                        "p10": 9.0,
                        "p90": 13.0,
                        "scored": True,
                    },
                    {
                        "timestamp": "2026-06-01T03:00:00Z",
                        "actual": 9.5,
                        "p10": 8.0,
                        "p90": 11.5,
                        "scored": True,
                    },
                ],
            }
        ]
    }
    db = _mock_db_execute_sequence(exp, [])

    out = await run_coverage_backtest_service(
        db,
        user_id=7,
        request=CoverageBacktestRequest(experiment_id=42, alpha=0.20),
    )
    assert out["data_source"] == "database_experiment"
    assert out["hydrated_experiment_id"] == 42
    assert out["n_samples"] == 4
    assert out["n_exceedances"] == 1
    assert out["hydration_notes"]


@pytest.mark.asyncio
async def test_coverage_backtest_service_raises_not_found_for_foreign_or_missing_experiment() -> (
    None
):
    db = _mock_db_execute_sequence(None)
    with pytest.raises(ForecastVerificationNotFoundError):
        await run_coverage_backtest_service(
            db,
            user_id=7,
            request=CoverageBacktestRequest(experiment_id=999),
        )


@pytest.mark.asyncio
async def test_coverage_backtest_service_rejects_experiment_without_intervals() -> None:
    exp = MagicMock(spec=Experiment)
    exp.id = 43
    exp.created_by = 7
    exp.results = {"metrics": {"rmse": 1.2}}
    db = _mock_db_execute_sequence(exp, [])

    with pytest.raises(
        ForecastVerificationValidationError,
        match="no paired actuals and prediction intervals",
    ):
        await run_coverage_backtest_service(
            db,
            user_id=7,
            request=CoverageBacktestRequest(experiment_id=43),
        )


@pytest.mark.asyncio
async def test_diebold_mariano_service_hydrates_and_aligns_forecast_actuals() -> None:
    exp_cand = MagicMock(spec=Experiment)
    exp_cand.id = 101
    exp_cand.created_by = 5
    exp_cand.results = None

    exp_base = MagicMock(spec=Experiment)
    exp_base.id = 102
    exp_base.created_by = 5
    exp_base.results = None

    t0 = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    cand_rows: list[ForecastActual] = []
    base_rows: list[ForecastActual] = []
    for i in range(12):
        ts = t0 + timedelta(hours=i)
        y = 20.0 + i * 0.5
        c_row = MagicMock(spec=ForecastActual)
        c_row.valid_time = ts
        c_row.actual_value = y
        c_row.predicted_value = y + (0.2 if i % 2 == 0 else -0.25)
        cand_rows.append(c_row)

        b_row = MagicMock(spec=ForecastActual)
        b_row.valid_time = ts
        b_row.actual_value = y
        b_row.predicted_value = y + (2.0 if i % 2 == 0 else -2.5)
        base_rows.append(b_row)

    db = _mock_db_execute_sequence(exp_cand, exp_base, cand_rows, base_rows)
    out = await run_diebold_mariano_service(
        db,
        user_id=5,
        request=DieboldMarianoRequest(
            candidate_experiment_id=101,
            baseline_experiment_id=102,
            loss_fn="mse",
            horizon=1,
        ),
    )
    assert out["data_source"] == "database_experiments"
    assert out["hydrated_candidate_experiment_id"] == 101
    assert out["hydrated_baseline_experiment_id"] == 102
    assert out["n_samples"] == 12
    assert out["statistically_significant"] is True
    assert out["winner"] == "candidate"
