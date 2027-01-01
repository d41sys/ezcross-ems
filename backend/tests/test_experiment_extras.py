"""Tests for experiment clone, results export, model registry, and dataset
validation added in the forecasting overhaul."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.experiments import ExperimentCreate
from app.services.dataset_validation import (
    DatasetValidationError,
    validate_dataset_frame,
)
from app.services.engine_registry import list_engines
from app.services.metalearn_aggregator_service import list_metalearn_dataset_summaries


@pytest.mark.skipif(
    not list_metalearn_dataset_summaries(),
    reason="the MetaLearn datasets are not shipped in this repo",
)
def test_metalearn_dataset_summaries_include_building_counts() -> None:
    summaries = list_metalearn_dataset_summaries()

    assert summaries
    assert all(set(summary) == {"name", "building_count"} for summary in summaries)
    assert all(summary["building_count"] >= 1 for summary in summaries)


def test_experiment_create_rejects_metalearn_capacity_overflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    with pytest.raises(ValueError, match="exceeds dataset capacity"):
        ExperimentCreate(
            engine_id="metalearn",
            service="optimisation",
            algorithm_ids=[],
            kpi_ids=[],
            metalearn_config={
                "dataset_name": "test_dataset",
                "buildings": ["Building_1", "Building_2", "Building_3"],
            },
        )


def test_experiment_create_accepts_valid_profile_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    model = ExperimentCreate(
        engine_id="metalearn",
        service="optimisation",
        algorithm_ids=[],
        kpi_ids=[],
        metalearn_config={
            "dataset_name": "test_dataset",
            "buildings": ["Alpha", "Beta"],
            "profile_map": {"Alpha": "Building_2", "Beta": "Building_1"},
        },
    )
    assert model.metalearn_config is not None
    assert model.metalearn_config["profile_map"] == {
        "Alpha": "Building_2",
        "Beta": "Building_1",
    }


def test_experiment_create_rejects_profile_map_unknown_real_building(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    with pytest.raises(ValueError, match="not.*in metalearn_config.buildings"):
        ExperimentCreate(
            engine_id="metalearn",
            service="optimisation",
            algorithm_ids=[],
            kpi_ids=[],
            metalearn_config={
                "dataset_name": "test_dataset",
                "buildings": ["Alpha"],
                "profile_map": {"Ghost": "Building_1"},
            },
        )


def test_experiment_create_rejects_profile_map_unknown_canned_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    with pytest.raises(ValueError, match="unknown dataset"):
        ExperimentCreate(
            engine_id="metalearn",
            service="optimisation",
            algorithm_ids=[],
            kpi_ids=[],
            metalearn_config={
                "dataset_name": "test_dataset",
                "buildings": ["Alpha"],
                "profile_map": {"Alpha": "Building_99"},
            },
        )


def test_experiment_create_rejects_duplicate_profile_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    with pytest.raises(ValueError, match="same dataset profile"):
        ExperimentCreate(
            engine_id="metalearn",
            service="optimisation",
            algorithm_ids=[],
            kpi_ids=[],
            metalearn_config={
                "dataset_name": "test_dataset",
                "buildings": ["Alpha", "Beta"],
                "profile_map": {"Alpha": "Building_1", "Beta": "Building_1"},
            },
        )


async def test_create_metalearn_experiment_returns_422_when_capacity_is_exceeded(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.services.metalearn_aggregator_service.list_metalearn_buildings",
        lambda _dataset_name: ["Building_1", "Building_2"],
    )

    response = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Over-capacity run",
            "engine_id": "metalearn",
            "service": "optimisation",
            "algorithm_ids": [],
            "kpi_ids": [],
            "metalearn_config": {
                "dataset_name": "test_dataset",
                "buildings": ["Building_1", "Building_2", "Building_3"],
            },
        },
    )

    assert response.status_code == 422, response.text
    assert "exceeds dataset capacity" in response.text


class _DummyResult:
    id = "test-task-id"


def _first_engine_id() -> str:
    return list_engines()[0].id


# --------------------------------------------------------------------------
# Dataset validation (unit)
# --------------------------------------------------------------------------


def test_validate_dataset_frame_reports_clean_series(tmp_path: Path) -> None:
    csv_path = tmp_path / "ok.csv"
    rows = ["DateTime,load"]
    for hour in range(48):
        rows.append(f"2026-01-{1 + hour // 24:02d}T{hour % 24:02d}:00:00,{100 + hour}")
    csv_path.write_text("\n".join(rows), encoding="utf-8")

    report = validate_dataset_frame(csv_path)

    assert report["timeColumn"] == "DateTime"
    assert report["resolutionMinutes"] == 60
    assert report["monotonic"] is True
    assert "load" in report["numericColumns"]
    assert report["ok"] is True


def test_validate_dataset_frame_flags_missing_time_column(tmp_path: Path) -> None:
    csv_path = tmp_path / "notime.csv"
    csv_path.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")

    report = validate_dataset_frame(csv_path)
    assert report["timeColumn"] is None
    assert any("date/time" in w for w in report["warnings"])
    assert report["ok"] is False


def test_validate_dataset_frame_rejects_empty(tmp_path: Path) -> None:
    csv_path = tmp_path / "empty.csv"
    csv_path.write_text("", encoding="utf-8")
    with pytest.raises(DatasetValidationError):
        validate_dataset_frame(csv_path)


# --------------------------------------------------------------------------
# Model registry endpoint
# --------------------------------------------------------------------------


async def test_models_endpoint_returns_empty_for_missing_dir(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("EZCROSS_MODEL_DIR", str(tmp_path / "no-models"))
    resp = await auth_client.get("/api/v1/models")
    assert resp.status_code == 200
    assert resp.json() == []


async def test_model_comparison_endpoint_excludes_placeholder_metrics(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.get("/api/v1/experiments/models/comparison")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["models"]
    assert all(model["status"] != "placeholder" for model in body["models"])
    assert {model["id"] for model in body["models"]}.isdisjoint(
        {"gru", "lstm", "xgboost"}
    )


# --------------------------------------------------------------------------
# Clone + export
# --------------------------------------------------------------------------


async def _create_optimisation_experiment(
    auth_client: AsyncClient,
    environment_id: int,
) -> int:
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Opt run",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def test_clone_experiment_sets_parent_and_queues(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    source_id = await _create_optimisation_experiment(auth_client, environment_id)

    resp = await auth_client.post(f"/api/v1/experiments/{source_id}/clone")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["parent_id"] == source_id
    assert body["id"] != source_id
    assert body["status"] == "queued"
    assert body["name"].endswith("(copy)")


async def test_create_experiment_persists_and_clones_building_ids(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    bld = await auth_client.post(
        f"/api/v1/environments/{environment_id}/buildings",
        json={"name": "Office A", "building_type": "OFFICE", "floor_area_m2": 500.0},
    )
    assert bld.status_code == 201, bld.text
    building_id = bld.json()["id"]

    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Scoped run",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
            "optimization_scope": "building",
            "building_ids": [building_id],
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["building_ids"] == [building_id]

    clone = await auth_client.post(f"/api/v1/experiments/{resp.json()['id']}/clone")
    assert clone.status_code == 201, clone.text
    assert clone.json()["building_ids"] == [building_id]


async def test_export_results_json_and_csv(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    exp_id = await _create_optimisation_experiment(auth_client, environment_id)

    json_resp = await auth_client.get(
        f"/api/v1/experiments/{exp_id}/export?format=json"
    )
    assert json_resp.status_code == 200
    assert json_resp.headers["content-type"].startswith("application/json")

    csv_resp = await auth_client.get(f"/api/v1/experiments/{exp_id}/export?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]

    bad = await auth_client.get(f"/api/v1/experiments/{exp_id}/export?format=xml")
    assert bad.status_code == 422


async def test_create_and_export_day_ahead_aggregator_experiment(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Day-Ahead Aggregator Run",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["day_ahead_aggregator"],
            "kpi_ids": ["aggregator_margin", "coordination_savings"],
        },
    )
    assert resp.status_code == 201, resp.text
    exp_id = resp.json()["id"]
    assert resp.json()["algorithm_ids"] == ["day_ahead_aggregator"]

    csv_resp = await auth_client.get(f"/api/v1/experiments/{exp_id}/export?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]


@pytest.mark.asyncio
async def test_list_experiments_summary_schema_excludes_large_result_blobs(
    auth_client: AsyncClient,
    environment_id: int,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GET /experiments returns summary schema without large blobs, while GET /experiments/{id} keeps them."""
    from sqlalchemy import select

    from app.models.enums import ExperimentStatus
    from app.models.experiment import Experiment

    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Heavy results run",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["milp"],
            "kpi_ids": ["total_cost_eur"],
        },
    )
    assert resp.status_code == 201, resp.text
    exp_id = resp.json()["id"]

    # Attach large result fields directly in DB
    res = await db.execute(select(Experiment).where(Experiment.id == exp_id))
    exp = res.scalar_one()
    exp.results = {
        "metrics": {"total_cost_eur": 250.5, "peak_reduction_pct": 14.2},
        "chartData": [{"t": "2026-01-01T00:00:00Z", "v": 1.23}] * 500,
        "forecastRows": [{"t": "2026-01-01T00:00:00Z", "actual": 2.0}] * 500,
        "forecastWindows": [{"day": "2026-01-01", "rows": []}] * 10,
        "aggregatorChartData": [{"t": "00:00"}] * 100,
        "buildingChartData": {"B1": [{"t": "00:00"}]},
        "dataframeRows": [{"row": 1}] * 100,
        "rawOutput": "solver completed",
    }
    exp.status = ExperimentStatus.COMPLETED
    await db.commit()

    # 1. List route: returns summary schema without large blobs
    list_resp = await auth_client.get("/api/v1/experiments")
    assert list_resp.status_code == 200, list_resp.text
    items = list_resp.json()
    matching = [item for item in items if item["id"] == exp_id]
    assert len(matching) == 1
    summary_item = matching[0]

    summary_results = summary_item.get("results")
    assert summary_results is not None
    # Metrics and lightweight metadata retained
    assert summary_results["metrics"] == {
        "total_cost_eur": 250.5,
        "peak_reduction_pct": 14.2,
    }
    assert summary_results["rawOutput"] == "solver completed"
    # Large blobs stripped
    for heavy_key in [
        "chartData",
        "forecastRows",
        "forecastWindows",
        "aggregatorChartData",
        "buildingChartData",
        "dataframeRows",
    ]:
        assert heavy_key not in summary_results, (
            f"{heavy_key} should not be in list summary"
        )

    # 2. Detail route: keeps full result fields
    detail_resp = await auth_client.get(f"/api/v1/experiments/{exp_id}")
    assert detail_resp.status_code == 200, detail_resp.text
    detail_item = detail_resp.json()
    detail_results = detail_item.get("results")
    assert detail_results is not None
    assert "chartData" in detail_results
    assert len(detail_results["chartData"]) == 500
    assert "forecastRows" in detail_results
    assert len(detail_results["forecastRows"]) == 500
    assert "forecastWindows" in detail_results
    assert "aggregatorChartData" in detail_results
    assert "buildingChartData" in detail_results
    assert "dataframeRows" in detail_results
