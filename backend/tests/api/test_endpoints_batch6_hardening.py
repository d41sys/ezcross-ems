"""Unit and ASGI route hardening tests for API endpoints batch 6 (Issue #404).

Covers:
- activity.py
- comparisons.py
- csv_upload.py
- forecast_tasks.py
- models.py
- notifications.py
- sizing.py

Self-contained for ``pytest --noconftest`` execution without external DB/Redis.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

# Provide minimal non-credentialed env defaults before importing app modules.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://localhost:5432/digires_test"
)
os.environ.setdefault("SECRET_KEY", secrets.token_hex(32))

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.v1.endpoints import (
    activity,
    comparisons,
    csv_upload,
    forecast_tasks,
    models,
    notifications,
    sizing,
)
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.enums import AssetType, ComparisonStatus, Role
from app.schemas.activity import ActivityItem
from app.schemas.comparison import AlgorithmComparisonCreate
from app.schemas.sizing import SizingRecommendation, SizingResponse
from app.services.sizing_service import NoBuildingsError


def _fake_user(user_id: int = 1, role: Role = Role.PROSUMER) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id,
        email=f"user{user_id}@example.test",
        name=f"User {user_id}",
        role=role,
    )


def _build_app(
    router: Any,
    *,
    user: Any | None = None,
    override_auth: bool = True,
) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    async def _fake_db() -> Any:
        yield SimpleNamespace()

    app.dependency_overrides[get_db] = _fake_db
    if override_auth:
        resolved_user = user if user is not None else _fake_user()
        app.dependency_overrides[get_current_user] = lambda: resolved_user
    return TestClient(app)


# ===========================================================================
# 1. activity.py
# ===========================================================================


def test_activity_requires_auth() -> None:
    client = _build_app(activity.router, override_auth=False)
    resp = client.get("/api/v1/activity")
    assert resp.status_code in (401, 403)


def test_activity_rejects_unbounded_pagination_and_invalid_filters() -> None:
    client = _build_app(activity.router)

    assert client.get("/api/v1/activity", params={"skip": 10_001}).status_code == 422
    assert client.get("/api/v1/activity", params={"limit": 101}).status_code == 422
    assert (
        client.get("/api/v1/activity", params={"environment_id": 0}).status_code == 422
    )
    assert (
        client.get("/api/v1/activity", params={"environment_id": -3}).status_code == 422
    )
    assert (
        client.get(
            "/api/v1/activity",
            params=[("environment_id", str(i)) for i in range(1, 52)],
        ).status_code
        == 422
    )
    assert (
        client.get("/api/v1/activity", params={"q": "bad\x00query"}).status_code == 422
    )
    assert (
        client.get("/api/v1/activity", params={"q": "bad\x07bell"}).status_code == 422
    )


def test_activity_deduplicates_filters_and_normalizes_blank_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    sample_item = ActivityItem(
        id="environment:1:created",
        category="environment",
        action="created",
        object_type="environment",
        object_id=1,
        object_name="Campus",
        status="draft",
        detail="lec",
        environment_id=1,
        environment_name="Campus",
        forecast_task_id=None,
        schedule_id=None,
        actor_name="User 7",
        occurred_at=datetime.now(UTC),
    )

    async def _fake_list_activity(
        db: Any,
        user_id: int,
        **kwargs: Any,
    ) -> tuple[list[ActivityItem], int]:
        captured["user_id"] = user_id
        captured.update(kwargs)
        return [sample_item], 5

    monkeypatch.setattr(activity, "list_activity", _fake_list_activity)
    client = _build_app(activity.router, user=_fake_user(user_id=7))

    resp = client.get(
        "/api/v1/activity",
        params=[
            ("category", "environment"),
            ("category", "environment"),
            ("environment_id", "2"),
            ("environment_id", "2"),
            ("environment_id", "5"),
            ("q", "   "),
            ("skip", "1"),
            ("limit", "10"),
        ],
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 5
    assert body["has_more"] is True
    assert captured["user_id"] == 7
    assert captured["categories"] == ["environment"]
    assert captured["environment_ids"] == [2, 5]
    assert captured["search"] is None


# ===========================================================================
# 2. comparisons.py
# ===========================================================================


def _valid_comparison_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "year": 2024,
        "pv_factor": 2.0,
        "bat_capacity_kwh": 100.0,
        "bat_power_kw": 50.0,
        "soc_min": 0.2,
        "soc_max": 0.9,
        "soc_initial": 0.5,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "power_contract_kw": 80.0,
        "mpc_horizon_hours": 24,
        "mpc_step_hours": 4,
    }
    body.update(overrides)
    return body


def _comparison_record(comparison_id: int = 11, **overrides: Any) -> SimpleNamespace:
    data: dict[str, Any] = {
        "id": comparison_id,
        "building_id": 3,
        "year": 2024,
        "pv_factor": 2.0,
        "bat_capacity_kwh": 100.0,
        "bat_power_kw": 50.0,
        "soc_min": 0.2,
        "soc_max": 0.9,
        "soc_initial": 0.5,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "power_contract_kw": 80.0,
        "status": ComparisonStatus.PENDING,
        "task_id": "task-1",
        "error_message": None,
        "rule_based_kpis": None,
        "milp_kpis": None,
        "mpc_kpis": None,
        "rule_based_dispatch": None,
        "milp_dispatch": None,
        "mpc_dispatch": None,
        "mpc_horizon_hours": 24,
        "mpc_step_hours": 4,
        "created_at": datetime.now(UTC),
        "completed_at": None,
        "solve_time_s": None,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_comparisons_require_auth_and_positive_ids() -> None:
    unauth = _build_app(comparisons.router, override_auth=False)
    assert unauth.get("/api/v1/comparisons/1").status_code in (401, 403)

    client = _build_app(comparisons.router)
    assert client.get("/api/v1/comparisons/0").status_code == 422
    assert client.get("/api/v1/buildings/0/comparisons").status_code == 422
    assert client.delete("/api/v1/comparisons/-1").status_code == 422
    assert (
        client.get("/api/v1/buildings/1/comparisons", params={"limit": 201}).status_code
        == 422
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"soc_min": 0.8, "soc_max": 0.8, "soc_initial": 0.8},
        {"soc_min": 0.8, "soc_max": 0.5, "soc_initial": 0.6},
        {"soc_min": 0.2, "soc_max": 0.9, "soc_initial": 0.1},
        {"mpc_horizon_hours": 4, "mpc_step_hours": 8},
    ],
)
def test_comparisons_reject_invalid_physical_invariants(
    overrides: dict[str, Any],
) -> None:
    client = _build_app(comparisons.router)
    resp = client.post(
        "/api/v1/buildings/1/comparisons",
        json=_valid_comparison_body(**overrides),
    )
    assert resp.status_code == 422, resp.text


def test_comparisons_validate_rejects_non_finite_float() -> None:
    # The request schema owns this rejection (#166); the endpoint guard stays as
    # defense in depth for payloads built without validation.
    with pytest.raises(ValidationError, match="bat_capacity_kwh"):
        AlgorithmComparisonCreate(
            **_valid_comparison_body(bat_capacity_kwh=float("inf"))
        )
    payload = AlgorithmComparisonCreate(**_valid_comparison_body()).model_copy(
        update={"bat_capacity_kwh": float("inf")}
    )
    with pytest.raises(HTTPException) as exc_info:
        comparisons._validate_comparison_payload(payload)
    assert exc_info.value.status_code == 422


def test_comparisons_idor_conceals_existence_with_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        comparisons,
        "get_algorithm_comparison",
        AsyncMock(return_value=_comparison_record(comparison_id=99)),
    )
    monkeypatch.setattr(
        comparisons,
        "_get_building_or_404",
        AsyncMock(
            side_effect=HTTPException(status_code=404, detail="Building not found")
        ),
    )
    client = _build_app(comparisons.router, user=_fake_user(user_id=2))
    resp = client.get("/api/v1/comparisons/99")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Comparison not found"


def test_comparisons_broker_failure_marks_failed_and_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _comparison_record(comparison_id=42)
    update_status = AsyncMock(return_value=created)

    monkeypatch.setattr(
        comparisons, "_get_building_or_404", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(
        comparisons, "get_building_timeseries", AsyncMock(return_value=object())
    )
    monkeypatch.setattr(
        comparisons, "create_algorithm_comparison", AsyncMock(return_value=created)
    )
    monkeypatch.setattr(
        comparisons, "update_algorithm_comparison_status", update_status
    )
    monkeypatch.setattr(
        comparisons.run_comparison_task,
        "delay",
        lambda _cid: (_ for _ in ()).throw(OSError("redis down")),
    )

    client = _build_app(comparisons.router)
    resp = client.post("/api/v1/buildings/3/comparisons", json=_valid_comparison_body())
    assert resp.status_code == 503
    update_status.assert_awaited_once()
    assert update_status.await_args.kwargs["status"] == ComparisonStatus.FAILED


def test_comparisons_list_paginates_and_dispatch_rejects_non_finite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        comparisons, "_get_building_or_404", AsyncMock(return_value=object())
    )
    list_page = AsyncMock(return_value=[_comparison_record(2), _comparison_record(3)])
    monkeypatch.setattr(comparisons, "list_algorithm_comparisons", list_page)

    client = _build_app(comparisons.router)
    resp = client.get("/api/v1/buildings/3/comparisons", params={"skip": 1, "limit": 2})
    assert resp.status_code == 200
    assert [row["id"] for row in resp.json()] == [2, 3]
    assert list_page.await_args is not None
    assert list_page.await_args.kwargs == {"building_id": 3, "skip": 1, "limit": 2}

    corrupt = _comparison_record(
        12,
        rule_based_dispatch={"demand": [1.0, float("nan")]},
        milp_dispatch={"demand": [1.0, 2.0]},
        mpc_dispatch={"demand": [1.0, 2.0]},
    )
    monkeypatch.setattr(
        comparisons, "get_algorithm_comparison", AsyncMock(return_value=corrupt)
    )
    bad_dispatch = client.get("/api/v1/comparisons/12/dispatch")
    assert bad_dispatch.status_code == 500


# ===========================================================================
# 3. csv_upload.py
# ===========================================================================


def _make_csv(rows: list[str]) -> bytes:
    return "\n".join(rows).encode("utf-8")


def test_csv_upload_requires_auth_and_positive_building_id() -> None:
    unauth = _build_app(csv_upload.router, override_auth=False)
    resp = unauth.post(
        "/api/v1/csv/demand-profile",
        files={
            "file": (
                "d.csv",
                b"timestamp,demand_kw\n2024-01-01 00:00:00,1.0\n",
                "text/csv",
            )
        },
    )
    assert resp.status_code in (401, 403)

    client = _build_app(csv_upload.router)
    bad_bid = client.post(
        "/api/v1/csv/demand-profile",
        params={"building_id": 0},
        files={
            "file": (
                "d.csv",
                b"timestamp,demand_kw\n2024-01-01 00:00:00,1.0\n",
                "text/csv",
            )
        },
    )
    assert bad_bid.status_code == 422


def test_csv_upload_enforces_building_and_workspace_idor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        csv_upload,
        "get_building",
        AsyncMock(return_value=SimpleNamespace(id=5, environment_id=10)),
    )
    monkeypatch.setattr(
        csv_upload,
        "get_environment",
        AsyncMock(return_value=SimpleNamespace(id=10, user_id=1, workspace_id=77)),
    )
    monkeypatch.setattr(
        csv_upload.workspace_repository,
        "get_member",
        AsyncMock(return_value=None),
    )

    client = _build_app(csv_upload.router, user=_fake_user(user_id=1))
    resp = client.post(
        "/api/v1/csv/demand-profile",
        params={"building_id": 5},
        files={
            "file": (
                "d.csv",
                b"timestamp,demand_kw\n2024-01-01 00:00:00,1.0\n",
                "text/csv",
            )
        },
    )
    assert resp.status_code == 404


def test_csv_upload_enforces_size_cap_encoding_control_chars_and_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _build_app(csv_upload.router)

    # Disallowed extension
    ext_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("payload.exe", b"demand_kw\n1.0\n", "text/csv")},
    )
    assert ext_resp.status_code == 400

    # Disallowed content type
    mime_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("d.csv", b"demand_kw\n1.0\n", "text/html")},
    )
    assert mime_resp.status_code == 400

    # Empty upload
    empty_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("d.csv", b"", "text/csv")},
    )
    assert empty_resp.status_code == 400

    # NUL byte
    nul_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("d.csv", b"demand_kw\n1.0\x00\n", "text/csv")},
    )
    assert nul_resp.status_code == 422

    # Invalid UTF-8
    utf8_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("d.csv", b"\xff\xfe\xfd", "text/csv")},
    )
    assert utf8_resp.status_code == 422

    # Control char
    ctrl_resp = client.post(
        "/api/v1/csv/demand-profile",
        files={"file": ("d.csv", b"demand_kw\x07\n1.0\n", "text/csv")},
    )
    assert ctrl_resp.status_code == 422

    # Size cap enforced via streaming read
    monkeypatch.setattr(csv_upload, "_MAX_FILE_SIZE", 32)
    monkeypatch.setattr(csv_upload, "_READ_CHUNK_SIZE", 16)
    big_resp = client.post(
        "/api/v1/csv/pv-generation",
        files={"file": ("pv.csv", b"pv_kw\n" + b"1.0\n" * 20, "text/csv")},
    )
    assert big_resp.status_code == 413


def test_csv_upload_rejects_non_finite_and_neutralizes_formula_injection() -> None:
    client = _build_app(csv_upload.router)

    # Non-finite inf in demand and PV
    inf_csv = _make_csv(["timestamp,demand_kw", "2024-01-01 00:00:00,inf"])
    assert (
        client.post(
            "/api/v1/csv/demand-profile",
            params={"expected_hours": 24},
            files={"file": ("d.csv", inf_csv, "text/csv; charset=utf-8")},
        ).status_code
        == 422
    )
    pv_inf_csv = _make_csv(["timestamp,pv_kw", "2024-01-01 00:00:00,1e309"])
    assert (
        client.post(
            "/api/v1/csv/pv-generation",
            params={"expected_hours": 24},
            files={"file": ("pv.csv", pv_inf_csv, "text/csv")},
        ).status_code
        == 422
    )

    # Formula cells neutralized in preview while plain negative numbers remain intact
    formula_csv = _make_csv(
        [
            "timestamp,demand_kw,note,temp_c",
            "2024-01-01 00:00:00,12.5,=CMD|' /C calc'!A0,-4.5",
            "2024-01-01 01:00:00,13.0,+1+1,+3.2",
            "2024-01-01 02:00:00,14.0,@SUM(A1:A2),0.0",
        ]
    )
    ok_resp = client.post(
        "/api/v1/csv/demand-profile",
        params={"expected_hours": 24},
        files={"file": ("d.csv", formula_csv, "text/csv; charset=utf-8")},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    preview = ok_resp.json()["preview"]
    assert preview[0]["note"].startswith("'")
    assert preview[0]["temp_c"] == "-4.5"
    assert preview[1]["note"].startswith("'")
    assert preview[1]["temp_c"] == "+3.2"
    assert preview[2]["note"].startswith("'")


# ===========================================================================
# 4. forecast_tasks.py
# ===========================================================================


def test_forecast_tasks_require_auth_and_positive_ids() -> None:
    unauth = _build_app(forecast_tasks.router, override_auth=False)
    assert unauth.get("/api/v1/forecast-tasks").status_code in (401, 403)

    client = _build_app(forecast_tasks.router)
    assert client.get("/api/v1/forecast-tasks/0").status_code == 422
    assert client.delete("/api/v1/forecast-tasks/-5").status_code == 422
    assert (
        client.get("/api/v1/forecast-tasks", params={"workspace_id": 0}).status_code
        == 422
    )
    assert (
        client.get("/api/v1/forecast-tasks", params={"limit": 201}).status_code == 422
    )
    assert (
        client.get("/api/v1/forecast-tasks/1/runs", params={"limit": 201}).status_code
        == 422
    )


def test_forecast_tasks_enforce_workspace_and_dataset_idor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        forecast_tasks.workspace_repository,
        "get_by_id",
        AsyncMock(return_value=SimpleNamespace(id=50)),
    )
    monkeypatch.setattr(
        forecast_tasks.workspace_repository,
        "get_member",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        forecast_tasks.dataset_repository,
        "get_by_id",
        AsyncMock(return_value=SimpleNamespace(id=88, uploaded_by=999)),
    )

    client = _build_app(forecast_tasks.router, user=_fake_user(user_id=1))

    # Non-member workspace blocked on list, create, update
    assert (
        client.get("/api/v1/forecast-tasks", params={"workspace_id": 50}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/forecast-tasks",
            json={
                "name": "Cross-tenant WS",
                "forecast_type": "electric_demand",
                "workspace_id": 50,
            },
        ).status_code
        == 403
    )
    assert (
        client.patch("/api/v1/forecast-tasks/1", json={"workspace_id": 50}).status_code
        == 403
    )

    # Unowned dataset blocked on create, update, profile
    assert (
        client.post(
            "/api/v1/forecast-tasks",
            json={
                "name": "Cross-tenant DS",
                "forecast_type": "electric_demand",
                "dataset_id": 88,
            },
        ).status_code
        == 404
    )
    assert (
        client.patch("/api/v1/forecast-tasks/1", json={"dataset_id": 88}).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/forecast-tasks/1/profile", json={"dataset_id": 88}
        ).status_code
        == 404
    )

    # Blank / control-char task name rejected
    assert (
        client.post(
            "/api/v1/forecast-tasks",
            json={"name": "   ", "forecast_type": "electric_demand"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/forecast-tasks",
            json={"name": "bad\x00name", "forecast_type": "electric_demand"},
        ).status_code
        == 422
    )


def test_forecast_tasks_list_paginates_before_enrich(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)

    def _task_dict(tid: int) -> dict[str, Any]:
        return {
            "id": tid,
            "workspace_id": None,
            "owner_id": 1,
            "name": f"Task {tid}",
            "forecast_type": "electric_demand",
            "historical_source": {},
            "start_date": None,
            "end_date": None,
            "dataset_id": None,
            "target_column": None,
            "timestamp_column": None,
            "series_id_column": None,
            "column_mappings": {},
            "eda_profile": None,
            "dataset_fingerprint": None,
            "use_multivariate": False,
            "covariate_provider": None,
            "covariate_provider_config": {},
            "feature_pack": None,
            "selected_covariates": [],
            "model_id": "auto",
            "metrics": ["rmse"],
            "primary_metric": "rmse",
            "advanced_config": {},
            "latest_experiment_id": None,
            "latest_experiment": None,
            "schedule_policy": None,
            "created_at": now,
            "updated_at": now,
        }

    enriched_ids: list[int] = []

    async def _fake_enrich(_db: Any, task: Any) -> dict[str, Any]:
        enriched_ids.append(task.id)
        return _task_dict(task.id)

    monkeypatch.setattr(
        forecast_tasks.forecast_task_service,
        "list_forecast_tasks",
        AsyncMock(return_value=[SimpleNamespace(id=i) for i in range(1, 6)]),
    )
    monkeypatch.setattr(
        forecast_tasks.forecast_task_service,
        "enrich_task_response",
        _fake_enrich,
    )

    client = _build_app(forecast_tasks.router)
    resp = client.get("/api/v1/forecast-tasks", params={"skip": 2, "limit": 2})
    assert resp.status_code == 200, resp.text
    assert [row["id"] for row in resp.json()] == [3, 4]
    assert enriched_ids == [3, 4]


# ===========================================================================
# 5. models.py
# ===========================================================================


def test_models_role_gating_and_query_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(models, "EZCROSS_AVAILABLE", True)
    monkeypatch.setattr(models, "default_model_dir", lambda: tmp_path)
    monkeypatch.setattr(models, "list_forecast_models", lambda _d: [])

    unauth = _build_app(models.router, override_auth=False)
    assert unauth.get("/api/v1/models").status_code in (401, 403)

    prosumer = _build_app(models.router, user=_fake_user(role=Role.PROSUMER))
    assert prosumer.get("/api/v1/models", params={"limit": 501}).status_code == 422
    assert (
        prosumer.get("/api/v1/models", params={"resolution_minutes": 0}).status_code
        == 422
    )
    assert prosumer.delete("/api/v1/models/tide-load-v1").status_code == 403


def test_models_upload_streaming_cap_atomicity_and_symlink_delete_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(models, "EZCROSS_AVAILABLE", True)
    monkeypatch.setattr(models, "default_model_dir", lambda: tmp_path)

    admin = _build_app(models.router, user=_fake_user(role=Role.ADMIN))
    payload = b"binary-model-weights-v1"
    form = {
        "model_name": "TiDE Load",
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": "15",
        "horizon_steps": "96",
        "model_version": "1",
        "feature_columns": "load, temperature",
    }

    # Valid upload -> 201 + manifest + sha256
    created = admin.post(
        "/api/v1/models",
        data=form,
        files={"artifact": ("weights.pt", payload, "application/octet-stream")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["model_id"] == "tide-load-v1"
    assert body["artifact_sha256"] == hashlib.sha256(payload).hexdigest()
    assert (tmp_path / "tide-load-v1" / "model.pt").read_bytes() == payload
    manifest = json.loads((tmp_path / "tide-load-v1" / "model.json").read_text())
    assert manifest["feature_columns"] == ["load", "temperature"]

    # Duplicate upload -> 409
    dup = admin.post(
        "/api/v1/models",
        data=form,
        files={"artifact": ("weights.pt", payload, "application/octet-stream")},
    )
    assert dup.status_code == 409

    # Oversized upload -> 413 via bounded chunk reader
    monkeypatch.setattr(models, "_MAX_MODEL_SIZE", 10)
    monkeypatch.setattr(models, "_READ_CHUNK_SIZE", 4)
    too_big = admin.post(
        "/api/v1/models",
        data={**form, "model_version": "2"},
        files={"artifact": ("weights.pt", b"x" * 30, "application/octet-stream")},
    )
    assert too_big.status_code == 413

    # Traversal and symlink deletion rejected with 422
    assert admin.delete("/api/v1/models/a..b").status_code == 422
    assert admin.delete("/api/v1/models/.hidden").status_code == 422

    outside = tmp_path.parent / f"outside-{secrets.token_hex(4)}"
    outside.mkdir()
    try:
        symlink_dir = tmp_path / "evil-link-v1"
        symlink_dir.symlink_to(outside)
        sym_resp = admin.delete("/api/v1/models/evil-link-v1")
        assert sym_resp.status_code == 422
        assert outside.exists()
    finally:
        outside.rmdir()

    # Valid delete -> 204, second delete -> 404
    assert admin.delete("/api/v1/models/tide-load-v1").status_code == 204
    assert admin.delete("/api/v1/models/tide-load-v1").status_code == 404


# ===========================================================================
# 6. notifications.py
# ===========================================================================


def test_notifications_require_auth_and_validate_bounds() -> None:
    unauth = _build_app(notifications.router, override_auth=False)
    assert unauth.get("/api/v1/notifications").status_code in (401, 403)

    client = _build_app(notifications.router)
    assert client.get("/api/v1/notifications", params={"limit": 101}).status_code == 422
    assert client.get("/api/v1/notifications", params={"limit": 0}).status_code == 422
    assert (
        client.patch("/api/v1/notifications/0", json={"read": True}).status_code == 422
    )


def test_notifications_handles_null_metadata_and_enforces_user_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = SimpleNamespace(
        id=10,
        user_id=5,
        workspace_id=None,
        type="experiment",
        title="Run done",
        body=None,
        metadata_=None,
        read=False,
        created_at=datetime.now(UTC),
    )
    list_mock = AsyncMock(return_value=[row])
    count_mock = AsyncMock(return_value=-1)
    set_read_mock = AsyncMock(return_value=None)

    monkeypatch.setattr(notifications.NotificationService, "list_for_user", list_mock)
    monkeypatch.setattr(notifications.NotificationService, "count_unread", count_mock)
    monkeypatch.setattr(notifications.NotificationService, "set_read", set_read_mock)

    client = _build_app(notifications.router, user=_fake_user(user_id=5))
    listed = client.get("/api/v1/notifications")
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["metadata"] == {}
    assert list_mock.await_args.kwargs["user_id"] == 5

    unread = client.get("/api/v1/notifications/unread-count")
    assert unread.status_code == 200
    assert unread.json() == {"count": 0}

    not_owned = client.patch("/api/v1/notifications/10", json={"read": True})
    assert not_owned.status_code == 404


# ===========================================================================
# 7. sizing.py
# ===========================================================================


def test_sizing_requires_auth_and_positive_environment_id() -> None:
    unauth = _build_app(sizing.router, override_auth=False)
    assert unauth.post("/api/v1/environments/1/sizing/recommend").status_code in (
        401,
        403,
    )

    client = _build_app(sizing.router)
    assert client.post("/api/v1/environments/0/sizing/recommend").status_code == 422
    assert client.post("/api/v1/environments/-2/sizing/recommend").status_code == 422


def test_sizing_enforces_owner_and_workspace_scope_and_maps_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _build_app(sizing.router, user=_fake_user(user_id=3))

    # Other user's environment -> 404
    monkeypatch.setattr(
        sizing,
        "get_environment",
        AsyncMock(return_value=SimpleNamespace(id=7, user_id=99, workspace_id=None)),
    )
    assert client.post("/api/v1/environments/7/sizing/recommend").status_code == 404

    # Owned environment in workspace user no longer belongs to -> 404
    monkeypatch.setattr(
        sizing,
        "get_environment",
        AsyncMock(return_value=SimpleNamespace(id=7, user_id=3, workspace_id=12)),
    )
    monkeypatch.setattr(
        sizing.workspace_repository,
        "get_member",
        AsyncMock(return_value=None),
    )
    assert client.post("/api/v1/environments/7/sizing/recommend").status_code == 404

    # Authorized environment: NoBuildingsError & ValueError -> 422
    monkeypatch.setattr(
        sizing.workspace_repository,
        "get_member",
        AsyncMock(return_value=SimpleNamespace(user_id=3)),
    )
    monkeypatch.setattr(
        sizing,
        "recommend_environment_sizing",
        AsyncMock(side_effect=NoBuildingsError("Add at least one building")),
    )
    no_bldg = client.post("/api/v1/environments/7/sizing/recommend")
    assert no_bldg.status_code == 422
    assert "building" in no_bldg.json()["detail"]

    monkeypatch.setattr(
        sizing,
        "recommend_environment_sizing",
        AsyncMock(side_effect=ValueError("Corrupt weather profile")),
    )
    bad_val = client.post("/api/v1/environments/7/sizing/recommend")
    assert bad_val.status_code == 422

    # Non-finite sizing output: the schema rejects it at construction (#366);
    # an unvalidated response that slips past it still maps to an explicit 500.
    with pytest.raises(ValidationError, match="recommended_capacity_kw"):
        SizingRecommendation(
            asset_type=AssetType.SOLAR_PV,
            recommended_capacity_kw=float("nan"),
            unit="kWp",
            rationale="corrupt",
        )
    monkeypatch.setattr(
        sizing,
        "recommend_environment_sizing",
        AsyncMock(
            return_value=SizingResponse(
                environment_id=7,
                recommendations=[
                    SizingRecommendation.model_construct(
                        asset_type=AssetType.SOLAR_PV,
                        recommended_capacity_kw=float("nan"),
                        unit="kWp",
                        rationale="corrupt",
                    )
                ],
            )
        ),
    )
    nan_resp = client.post("/api/v1/environments/7/sizing/recommend")
    assert nan_resp.status_code == 500

    # Valid response -> 200
    monkeypatch.setattr(
        sizing,
        "recommend_environment_sizing",
        AsyncMock(
            return_value=SizingResponse(
                environment_id=7,
                recommendations=[
                    SizingRecommendation(
                        asset_type=AssetType.SOLAR_PV,
                        recommended_capacity_kw=42.5,
                        unit="kWp",
                        rationale="roof sized",
                    )
                ],
            )
        ),
    )
    ok_resp = client.post("/api/v1/environments/7/sizing/recommend")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["recommendations"][0]["recommended_capacity_kw"] == 42.5
