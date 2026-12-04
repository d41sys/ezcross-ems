"""Focused regression tests for backend critical fixes.

Covers:
- Agent provider adapter factory (fake / openai / disabled / unknown)
- 15-minute MTU native resolution preservation in CSV parser & optimization schemas
- Heuristic provenance marker on AlgorithmRecommendation
- ForecastAccuracyService.run_daily_accuracy_update with TZ-aware actuals
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.agent.providers import (
    FakeAgentModelAdapter,
    create_configured_adapter,
)
from app.services.csv_parser import parse_demand_csv, parse_pv_generation_csv
from app.services.explanation.algorithm_recommendation import (
    ScenarioProfile,
    recommend_algorithms,
)
from app.services.forecast_accuracy_service import ForecastAccuracyService
from app.services.optimization.schemas import AssetSpec, ProblemInputs, TariffSchedule


def _make_15min_csv(col_name: str, count: int = 96) -> bytes:
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    lines = [f"timestamp,{col_name}"]
    for idx in range(count):
        ts = (start + timedelta(minutes=15 * idx)).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"{ts},{1.0 + (idx % 4) * 0.5:.2f}")
    return "\n".join(lines).encode("utf-8")


def test_create_configured_adapter_selects_fake_and_rejects_disabled() -> None:
    adapter = create_configured_adapter("fake")
    assert isinstance(adapter, FakeAgentModelAdapter)

    with pytest.raises(RuntimeError, match="AGENT_PROVIDER is disabled"):
        create_configured_adapter("disabled")

    with pytest.raises(RuntimeError, match="Unsupported AGENT_PROVIDER"):
        create_configured_adapter("nonexistent")


def test_csv_parser_preserves_native_15min_mtu_when_requested() -> None:
    demand_csv = _make_15min_csv("demand_kw", count=96)

    preserved = parse_demand_csv(
        demand_csv, expected_hours=24, preserve_resolution=True
    )
    assert preserved.resolution_minutes == 15
    assert preserved.output_resolution_minutes == 15
    assert len(preserved.values) == 96
    assert preserved.warnings == []

    resampled = parse_demand_csv(
        demand_csv, expected_hours=24, preserve_resolution=False
    )
    assert resampled.resolution_minutes == 15
    assert resampled.output_resolution_minutes == 60
    assert len(resampled.values) == 24

    pv_csv = _make_15min_csv("pv_kw", count=96)
    pv_preserved = parse_pv_generation_csv(
        pv_csv, expected_hours=24, preserve_resolution=True
    )
    assert pv_preserved.output_resolution_minutes == 15
    assert len(pv_preserved.values) == 96


def test_optimization_schemas_support_15min_mtu_horizon_steps() -> None:
    tariffs = TariffSchedule(
        import_prices=[0.25] * 96,
        export_prices=[0.08] * 96,
        step_minutes=15,
    )
    inputs = ProblemInputs(
        environment_id=1,
        horizon_hours=24,
        step_minutes=15,
        pv_forecast_p50=[0.5] * 96,
        demand_forecast=[1.0] * 96,
        assets=[AssetSpec(asset_id=1, asset_type="SOLAR_PV", capacity_kw=10.0)],
        tariffs=tariffs,
    )
    assert inputs.horizon_steps == 96
    assert inputs.tariffs.step_minutes == 15


def test_algorithm_recommendation_marks_heuristic_prior_source() -> None:
    recs = recommend_algorithms(ScenarioProfile(has_battery=True, has_pv=True))
    assert recs
    assert recs[0].metrics_source == "heuristic_prior"
    assert recs[0].to_dict()["metrics_source"] == "heuristic_prior"


@pytest.mark.asyncio
async def test_run_daily_accuracy_update_processes_recent_actuals_and_detects_degradation() -> (
    None
):
    now = datetime.now(UTC)
    # 30-day history: accurate predictions 10 days ago, degraded predictions today
    old_rows = [
        SimpleNamespace(
            valid_time=now - timedelta(days=10, hours=i),
            predicted_value=10.0,
            actual_value=10.0,
            model_id="tide",
        )
        for i in range(10)
    ]
    recent_rows = [
        SimpleNamespace(
            valid_time=now - timedelta(hours=i + 1),
            predicted_value=20.0,
            actual_value=10.0,
            model_id="tide",
        )
        for i in range(4)
    ]

    service = ForecastAccuracyService(db=AsyncMock())
    service.repo = AsyncMock()
    service.repo.list_experiment_ids_since.return_value = [42]
    service.repo.get_by_time_range.return_value = recent_rows
    service.repo.get_by_experiment.return_value = old_rows + recent_rows

    summary = await service.run_daily_accuracy_update(lookback_hours=24)

    assert summary["processed_count"] == 4
    assert summary["experiments_updated"] == [42]
    assert len(summary["degradation_alerts"]) == 1
    assert summary["degradation_alerts"][0]["experiment_id"] == 42
    assert summary["degradation_alerts"][0]["degraded"] is True
