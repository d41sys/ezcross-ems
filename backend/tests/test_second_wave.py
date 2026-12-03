"""Tests for second-wave features: drift monitoring, schedules, SSE."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.services.engine_registry import list_engines
from app.services.monitoring.forecast_drift import (
    accuracy_trend,
    compute_drift_report,
    drift_verdict,
    population_stability_index,
)


class _DummyResult:
    id = "test-task-id"


def _first_engine_id() -> str:
    return list_engines()[0].id


# --------------------------------------------------------------------------
# Drift pure functions (unit)
# --------------------------------------------------------------------------


def test_accuracy_trend_sorted_by_date() -> None:
    exps = [
        {"id": 2, "created_at": "2026-02-01", "results": {"metrics": {"mae": 0.3}}},
        {"id": 1, "created_at": "2026-01-01", "results": {"metrics": {"mae": 0.5}}},
    ]
    trend = accuracy_trend(exps)
    assert len(trend) == 2
    assert trend[0]["experimentId"] == 1  # sorted ascending by date
    assert trend[1]["mae"] == 0.3


def test_population_stability_index_identical_distributions() -> None:
    same = [1.0, 2.0, 3.0, 4.0, 5.0] * 20
    psi = population_stability_index(same, same)
    assert psi == 0.0


def test_population_stability_index_divergent_distributions() -> None:
    ref = [0.0] * 100
    cur = [10.0] * 100
    psi = population_stability_index(ref, cur)
    assert psi > 0.25  # extreme drift


def test_drift_verdict_thresholds() -> None:
    assert drift_verdict(0.05) == "stable"
    assert drift_verdict(0.15) == "warning"
    assert drift_verdict(0.30) == "drift"


def test_compute_drift_report_returns_expected_keys() -> None:
    exp = {
        "id": 1,
        "created_at": "2026-01-01",
        "results": {
            "metrics": {"mae": 0.2},
            "forecastRows": [
                {"actual": float(i), "forecasted": float(i) + 0.1} for i in range(30)
            ],
        },
    }
    report = compute_drift_report(exp, [])
    assert "accuracyTrend" in report
    assert "psi" in report
    assert "driftVerdict" in report
    assert "message" in report
    assert report["driftVerdict"] in ("stable", "warning", "drift")


# --------------------------------------------------------------------------
# Schedules API
# --------------------------------------------------------------------------


async def test_create_and_list_and_delete_schedule(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    payload = {
        "name": "Daily forecast run",
        "template_config": {
            "engine_id": _first_engine_id(),
            "service": "forecasting",
            "algorithm_ids": ["seasonal_naive"],
            "kpi_ids": ["mae"],
        },
        "interval_seconds": 86400,
        "start_in_seconds": 60,
    }
    # Create
    resp = await auth_client.post("/api/v1/schedules", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    schedule_id = body["id"]
    assert body["enabled"] is True
    assert body["interval_seconds"] == 86400
    assert body["next_run_at"] is not None

    # List
    list_resp = await auth_client.get("/api/v1/schedules")
    assert list_resp.status_code == 200
    assert any(s["id"] == schedule_id for s in list_resp.json())

    # Patch (disable)
    patch_resp = await auth_client.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": False}
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["enabled"] is False

    # Delete
    del_resp = await auth_client.delete(f"/api/v1/schedules/{schedule_id}")
    assert del_resp.status_code == 204


async def test_create_schedule_requires_interval_or_cron(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(
        "/api/v1/schedules",
        json={"name": "bad", "template_config": {}},
    )
    assert resp.status_code == 422


# --------------------------------------------------------------------------
# SSE endpoint basic auth check
# --------------------------------------------------------------------------


async def test_sse_stream_rejects_query_token_and_accepts_header(
    auth_client: AsyncClient,
    environment_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.v1.endpoints.experiments.run_experiment_task.delay",
        lambda _id: _DummyResult(),
    )
    # One poll tick, then the generator ends with a timeout event.
    monkeypatch.setattr("app.api.v1.endpoints.experiments._SSE_MAX_TICKS", 1)
    monkeypatch.setattr("app.api.v1.endpoints.experiments._SSE_POLL_SECONDS", 0)
    resp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "SSE test",
            "environment_id": environment_id,
            "engine_id": _first_engine_id(),
            "service": "optimisation",
            "algorithm_ids": ["rule_based"],
            "kpi_ids": ["self_suff"],
        },
    )
    assert resp.status_code == 201
    exp_id = resp.json()["id"]
    url = f"/api/v1/experiments/{exp_id}/stream"
    bearer = auth_client.headers["Authorization"]
    jwt = bearer.removeprefix("Bearer ")

    # A valid token in the query string only is not accepted.
    query_only = await auth_client.get(
        url, params={"token": jwt}, headers={"Authorization": ""}
    )
    assert query_only.status_code == 401

    # The same token in the Authorization header is.
    with_header = await auth_client.get(url, headers={"Authorization": bearer})
    assert with_header.status_code == 200
    assert with_header.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in with_header.headers["cache-control"]
    assert with_header.text.startswith("data: ")
