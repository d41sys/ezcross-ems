"""Service-layer tests for conformal calibration, DB hydration, and reconciliation."""

from __future__ import annotations

import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.schemas.conformal_calibration import (
    HierarchicalReconciliationRequest,
    HierarchySpec,
    LoadPvAciRequest,
    RegimeShiftBacktestRequest,
)
from app.services import conformal_calibration_service
from app.services.conformal_calibration_service import (
    ConformalExperimentNotFoundError,
    ConformalInvalidInputError,
)


def _forecast_rows(n: int = 72) -> list[dict[str, float]]:
    return [
        {
            "actual": round(50.0 + 10.0 * math.sin(i * 0.4) + 1.5 * math.cos(i), 3),
            "forecasted": round(50.0 + 10.0 * math.sin(i * 0.4), 3),
        }
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_service_hydrates_owned_experiment_with_created_by(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_exp = SimpleNamespace(
        id=42,
        name="Befo Load Forecast",
        results={"forecastRows": _forecast_rows(72)},
    )
    get_mock = AsyncMock(return_value=fake_exp)
    monkeypatch.setattr(
        conformal_calibration_service.experiment_repository,
        "get_experiment",
        get_mock,
    )

    req = LoadPvAciRequest(series_kind="load", experiment_id=42, calibration_window=24)
    res = await conformal_calibration_service.run_load_pv_aci(
        AsyncMock(), user_id=7, request=req
    )

    get_mock.assert_awaited_once()
    _, kwargs = get_mock.call_args
    assert kwargs["created_by"] == 7
    assert res["hydrated_from_experiment"] == {
        "id": 42,
        "name": "Befo Load Forecast",
        "rows_extracted": 72,
        "total_rows": 72,
    }
    assert res["n_total_steps"] == 72


@pytest.mark.asyncio
async def test_service_raises_404_for_missing_or_foreign_experiment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        conformal_calibration_service.experiment_repository,
        "get_experiment",
        AsyncMock(return_value=None),
    )

    req = LoadPvAciRequest(series_kind="load", experiment_id=999, calibration_window=24)
    with pytest.raises(ConformalExperimentNotFoundError) as exc_info:
        await conformal_calibration_service.run_load_pv_aci(
            AsyncMock(), user_id=7, request=req
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_service_raises_422_when_experiment_has_no_forecast_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_exp = SimpleNamespace(id=55, name="Empty Exp", results={})
    monkeypatch.setattr(
        conformal_calibration_service.experiment_repository,
        "get_experiment",
        AsyncMock(return_value=empty_exp),
    )

    req = RegimeShiftBacktestRequest(series_kind="load", experiment_id=55)
    with pytest.raises(ConformalInvalidInputError) as exc_info:
        await conformal_calibration_service.run_regime_shift_backtest(
            AsyncMock(), user_id=7, request=req
        )
    assert exc_info.value.status_code == 422


def test_service_hierarchical_reconciliation_coherence_and_intervals() -> None:
    children = {
        "district": ["feeder_a", "feeder_b"],
        "feeder_a": ["b1", "b2"],
        "feeder_b": ["b3", "b4"],
    }
    base_forecasts = {
        "district": [110.0, 125.0, 95.0, 62.0],
        "feeder_a": [54.0, 62.0, 48.0, 16.0],
        "feeder_b": [49.0, 58.0, 44.0, 48.0],
        "b1": [28.0, 31.0, 24.0, 26.0],
        "b2": [
            24.0,
            29.0,
            22.0,
            -12.0,
        ],  # stays negative unconstrained -> triggers projection
        "b3": [25.0, 30.0, 21.0, 24.0],
        "b4": [23.0, 27.0, 22.0, 23.0],
    }
    residuals = {
        name: [
            round(0.8 * math.sin(t + idx) + 0.4 * math.cos(2 * t - idx), 4)
            for t in range(24)
        ]
        for idx, name in enumerate(base_forecasts)
    }

    req = HierarchicalReconciliationRequest(
        hierarchy=HierarchySpec(children=children),
        method="mint_shrink",
        base_forecasts=base_forecasts,
        residuals=residuals,
        non_negative=True,
        confidence_levels=[0.9],
        quantiles=[0.1, 0.5, 0.9],
    )
    res = conformal_calibration_service.run_hierarchical_reconciliation(request=req)

    assert res["coherence"]["base_max_incoherence"] > 1.0
    assert res["coherence"]["reconciled_max_incoherence"] < 1e-9
    assert res["coherence"]["is_coherent"] is True
    assert res["non_negative_projected_horizons"] >= 1
    assert res["prediction_intervals"] is not None
    assert "0.9" in res["prediction_intervals"]
    assert res["reconciled_quantiles"] is not None
    assert set(res["base_by_series"].keys()) == set(res["series_names"])
    for series_vals in res["reconciled_by_series"].values():
        assert all(v >= 0.0 for v in series_vals)
