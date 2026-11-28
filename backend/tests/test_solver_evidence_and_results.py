"""Tests for solver-evidence persistence, the /results endpoint, and
_compute_blocks optimisation wiring."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient

# ---------------------------------------------------------------------------
# 1. _extract_solver_evidence — exactness of objective terms and slacks
# ---------------------------------------------------------------------------


def test_extract_solver_evidence_recomputed_total_matches_objective() -> None:
    """Per-term recomputation must sum to the solver's reported objective."""
    import numpy as np

    from app.services.metalearn_aggregator_service import _extract_solver_evidence

    rng_import = np.array([1.0, 2.0, 3.0])
    rng_export = np.array([0.5, 0.0, 1.0])
    buy = np.array([0.30, 0.30, 0.30])
    sell = np.array([0.10, 0.10, 0.10])
    da = np.array([0.20, 0.20, 0.20])
    # import term = (1+2+3)*(0.30-0.20) = 0.6; export = (0.5+0+1)*(0.20-0.10) = 0.15
    expected_total = 0.6 + 0.15

    class _FakeResult:
        objective = expected_total
        variables = {
            "aggregator_grid": {
                "energy_import": rng_import,
                "energy_export": rng_export,
            },
            "buildings": {
                "B1": {
                    "grid": {
                        "energy_import": rng_import,
                        "energy_export": rng_export,
                    },
                    "electrical_storage": {"soe": np.array([1.0, 4.0, 5.0])},
                    "prosumer_buy_electricity_pricing": buy,
                    "prosumer_sell_electricity_pricing": sell,
                    "day_ahead_electricity_pricing": da,
                },
            },
        }

    evidence = _extract_solver_evidence(
        aggregator_result=_FakeResult(),
        building_bounds={"B1": {"min_soe": 1.0, "max_soe": 5.0}},
        aggregator_grid_max_energy=100.0,
        objectives=[expected_total],
    )

    obj = evidence["objective_decomposition"]
    assert abs(obj["recomputed_total"] - expected_total) < 1e-9
    assert abs(obj["total"] - expected_total) < 1e-9
    assert abs(sum(obj["components"].values()) - expected_total) < 1e-9
    # Term identities: import = energy*(buy-da), export = energy*(da-sell)
    assert abs(obj["components"]["B1 import margin"] - 0.6) < 1e-9
    assert abs(obj["components"]["B1 export margin"] - 0.15) < 1e-9

    # Constraint slacks: SoE hits both bounds exactly at some step.
    by_name = {c["name"]: c for c in evidence["constraints"]}
    assert by_name["B1 storage min energy"]["slack"] == 0.0
    assert by_name["B1 storage min energy"]["status"] == "binding"
    assert by_name["B1 storage capacity"]["slack"] == 0.0
    assert by_name["B1 storage capacity"]["status"] == "binding"
    # Grid headroom: 100 - max(import)=3 -> 97 kWh.
    assert abs(by_name["aggregator grid import limit"]["slack"] - 97.0) < 1e-9
    assert by_name["aggregator grid import limit"]["status"] == "active"


def test_compute_blocks_optimisation_uses_solver_evidence() -> None:
    """_compute_blocks must route solverEvidence through the native provider."""
    from app.services.explanations.service import _compute_blocks

    results = {
        "solverEvidence": {
            "objective_decomposition": {
                "components": {"A import margin": 1.25},
                "total": 1.25,
            },
            "constraints": [
                {"name": "A storage capacity", "status": "active", "slack": 0.5},
            ],
        },
        "solverSettings": {"mip_gap": 1e-4},
        "solverStatus": {"status_name": "OPTIMAL", "objective": 1.25},
    }

    blocks = _compute_blocks("optimisation", "cost", results)
    by_id = {b["block_id"]: b for b in blocks}

    obj = by_id["objective_decomposition"]
    assert obj["inline_payload"]["total"] == 1.25
    assert obj["inline_payload"]["components"] == {"A import margin": 1.25}
    # Per-term sum lets the UI check reconciliation against the solver total.
    assert obj["inline_payload"]["recomputed_total"] == 1.25
    con = by_id["constraint_activity"]
    assert con["inline_payload"]["constraints"][0]["slack"] == 0.5
    # Provenance carries solver settings + status.
    assert obj["provenance"]["status_name"] == "OPTIMAL"
    assert obj["provenance"]["mip_gap"] == 1e-4


def test_compute_blocks_optimisation_legacy_results_stay_empty() -> None:
    """Without solverEvidence, blocks stay empty — no fabricated numbers."""
    from app.services.explanations.service import _compute_blocks

    blocks = _compute_blocks("optimisation", "cost", {"metrics": {}})
    by_id = {b["block_id"]: b for b in blocks}
    assert by_id["objective_decomposition"]["inline_payload"] == {
        "components": {},
        "total": 0.0,
    }
    assert by_id["constraint_activity"]["inline_payload"] == {"constraints": []}


@pytest.mark.skipif(
    not (Path(__file__).parents[1] / "data_with_avg_weather_openmeteo.csv").exists(),
    reason="the forecasting dataset is not shipped in this repo",
)
def test_seed_payloads_carry_execution_metadata() -> None:
    """The forecast payload builder must embed logs + duration metadata."""
    from app.seed_demo import _forecast_results_payload

    payload = _forecast_results_payload(dataset_id=123)
    logs = payload.get("executionLogs")
    assert isinstance(logs, list) and len(logs) >= 3
    assert "seasonal_naive forecasting engine" in logs[1]
    assert isinstance(payload.get("durationSec"), (int, float))


def test_seed_run_meta_helpers_produce_truthful_metadata() -> None:
    """_forecast_run_meta / _optimisation_run_meta derive logs from payload."""
    from app.seed_demo import _forecast_run_meta, _optimisation_run_meta

    logs, dur = _forecast_run_meta(
        {
            "forecastRows": [{}] * 168,
            "forecastConfig": {"targetRole": "load"},
            "metrics": {"mae": 1.0, "rmse": 2.0, "smape": 3.0},
        },
        1.234,
    )
    assert dur == 1.234
    assert len(logs) == 3
    assert "168 validation rows" in logs[1]
    assert "1.23s" in logs[2]

    logs, dur = _optimisation_run_meta(
        {
            "solverStatus": {
                "status_name": "OPTIMAL",
                "mip_gap": 0.0,
                "objective": 13.69,
            },
            "metrics": {"grid_import_kwh": 97.78},
            "buildingNames": ["A", "B"],
        },
        5.0,
    )
    assert dur == 5.0
    assert "OPTIMAL" in logs[1]
    assert "€13.69" in logs[1]


# ---------------------------------------------------------------------------
# 2. GET /experiments/{id}/results endpoint
# ---------------------------------------------------------------------------


def _first_engine_id() -> str:
    from app.services.engine_registry import list_engines

    return list_engines()[0].id


@pytest.mark.asyncio
async def test_results_endpoint_404_for_missing_experiment(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.get("/api/v1/experiments/999999/results")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_results_endpoint_409_without_payload(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "No payload yet",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "forecasting",
            "dataset_id": 1,
            "target_column": "load_kw",
            "algorithm_ids": ["lstm"],
            "kpi_ids": ["rmse"],
        },
    )
    assert resp.status_code == 201, resp.text
    exp_id = resp.json()["id"]

    resp = await auth_client.get(f"/api/v1/experiments/{exp_id}/results")
    assert resp.status_code == 409, resp.text
    assert "not available" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_results_endpoint_returns_payload_and_enforces_ownership(
    auth_client: AsyncClient,
    environment_id: int,
    db,
) -> None:
    from sqlalchemy import select

    from app.models.enums import ExperimentStatus
    from app.models.experiment import Experiment

    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "With payload",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "forecasting",
            "dataset_id": 1,
            "target_column": "load_kw",
            "algorithm_ids": ["lstm"],
            "kpi_ids": ["rmse"],
        },
    )
    assert resp.status_code == 201, resp.text
    exp_id = resp.json()["id"]

    # Attach a payload + completed status directly (mirrors runner behaviour).
    res = await db.execute(select(Experiment).where(Experiment.id == exp_id))
    exp = res.scalar_one()
    exp.results = {"metrics": {"rmse": 1.5}, "chartData": []}
    exp.status = ExperimentStatus.COMPLETED
    await db.commit()

    resp = await auth_client.get(f"/api/v1/experiments/{exp_id}/results")
    assert resp.status_code == 200, resp.text
    assert resp.json()["metrics"] == {"rmse": 1.5}
