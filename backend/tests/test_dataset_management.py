"""Tests for Issue #33: content-addressed dataset storage, versioning, inspection, provenance, and safe delete."""

from __future__ import annotations

import datetime
import hashlib
import math
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException, UploadFile
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints import datasets as datasets_endpoint
from app.core.database import get_db
from app.main import app
from app.models.dataset import Dataset
from app.models.enums import DatasetCategory, FileType, WorkspaceRole
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.user import User
from app.repositories import workspace_repository
from app.services import forecast_task_service, library_service
from app.services.library_service import LibraryService
from app.tasks.experiment_task import run_experiment_task
from tests.conftest import TestSession


def _make_csv(days: int = 14, offset: float = 0.0) -> bytes:
    start = datetime.datetime(2026, 5, 1)
    lines = ["timestamp,load_kw"]
    for h in range(days * 24):
        ts = start + datetime.timedelta(hours=h)
        load = 50.0 + offset + 20.0 * math.sin(2.0 * math.pi * (h % 24) / 24.0)
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{load:.2f}")
    return "\n".join(lines).encode("utf-8")


def _all_files_under(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


async def _register_second_client() -> AsyncClient:
    """Create a second authenticated client representing a separate tenant/user."""

    async def override_get_db():  # type: ignore[no-untyped-def]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    uid = uuid.uuid4().hex[:8]
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": f"other-user-{uid}@example.com",
            "password": "testpassword123",
            "name": "Other User",
        },
    )
    assert resp.status_code == 201, resp.text
    client.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return client


@pytest.fixture
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(forecast_task_service, "UPLOAD_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def stub_celery_delay(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    queued: list[int] = []

    class _DummyResult:
        id = "dummy-celery-task-id"

    def _delay(experiment_id: int) -> _DummyResult:
        queued.append(experiment_id)
        return _DummyResult()

    monkeypatch.setattr(run_experiment_task, "delay", _delay)
    return queued


# ── Pure unit tests ───────────────────────────────────────────────────────────


async def test_dataset_upload_stops_reading_at_the_size_limit() -> None:
    class _LongStream(BytesIO):
        read_bytes = 0

        def read(self, size: int | None = -1) -> bytes:
            total = 2 * library_service.MAX_FILE_SIZE
            chunk = bytes(total if size is None or size < 0 else size)
            self.read_bytes += len(chunk)
            return chunk

    stream = _LongStream()
    with pytest.raises(HTTPException) as exc_info:
        await datasets_endpoint.upload_dataset(
            file=UploadFile(stream, filename="load.csv"),
            name="Load",
            description=None,
            category=DatasetCategory.OTHER,
            tags="[]",
            db=AsyncSession(),
            current_user=User(id=1),
        )

    assert exc_info.value.status_code == 413
    assert (
        stream.read_bytes
        <= library_service.MAX_FILE_SIZE + library_service.UPLOAD_CHUNK_SIZE
    )


def test_content_addressed_blob_deduplicates_on_disk(upload_dir: Path) -> None:
    payload = _make_csv(days=2)
    expected_hash = hashlib.sha256(payload).hexdigest()

    rel1, path1, hash1, dedup1 = LibraryService.save_content_addressed_blob(
        payload,
        filename="load.csv",
        file_type=FileType.CSV,
        workspace_id=7,
        user_id=1,
    )
    assert hash1 == expected_hash
    assert dedup1 is False
    assert path1.exists()
    assert f"blobs/{expected_hash[:2]}/{expected_hash}.csv" in rel1

    rel2, path2, hash2, dedup2 = LibraryService.save_content_addressed_blob(
        payload,
        filename="renamed_copy.csv",
        file_type=FileType.CSV,
        workspace_id=7,
        user_id=1,
        existing_file_path=rel1,
    )
    assert hash2 == expected_hash
    assert dedup2 is True
    assert rel2 == rel1
    assert path2 == path1
    assert len(_all_files_under(upload_dir)) == 1


def test_resolve_upload_path_rejects_traversal(upload_dir: Path) -> None:
    with pytest.raises(ValueError, match="outside upload root"):
        LibraryService.resolve_upload_path("../../etc/passwd")


def test_build_dataset_provenance_extracts_version_and_hash() -> None:
    ds = Dataset(
        id=42,
        workspace_id=3,
        name="Campus Load",
        file_type=FileType.CSV,
        category=DatasetCategory.DEMAND,
        file_path="3/blobs/ab/abcdef.csv",
        file_size_bytes=1234,
        row_count=24,
        metadata_={"version": 3, "content_hash": "abcdef1234"},
        tags=[],
        uploaded_by=9,
    )
    prov = LibraryService.build_dataset_provenance(ds)
    assert prov == {
        "dataset_id": 42,
        "name": "Campus Load",
        "version": 3,
        "content_hash": "abcdef1234",
        "file_path": "3/blobs/ab/abcdef.csv",
    }


# ── Integration tests: deduplication, versioning, inspect, ref-counted delete ─


@pytest.mark.asyncio
async def test_upload_same_file_twice_creates_single_blob_and_deduplicates(
    auth_client: AsyncClient,
    upload_dir: Path,
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload = _make_csv(days=3)
    expected_hash = hashlib.sha256(payload).hexdigest()

    first = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Campus Load", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("load_a.csv", BytesIO(payload), "text/csv")},
    )
    assert first.status_code == 201, first.text
    d1 = first.json()
    assert d1["deduplicated"] is False
    assert d1["version"] == 1
    assert d1["content_hash"] == expected_hash
    assert d1["previous_version_id"] is None

    second = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={
            "name": "Campus Load Duplicate",
            "file_type": "CSV",
            "category": "DEMAND",
        },
        files={"file": ("load_b.csv", BytesIO(payload), "text/csv")},
    )
    assert second.status_code == 201, second.text
    d2 = second.json()
    assert d2["deduplicated"] is True
    assert d2["content_hash"] == expected_hash
    assert d2["file_path"] == d1["file_path"]

    # Exactly ONE physical file exists on disk — zero copy step.
    files_on_disk = _all_files_under(upload_dir)
    assert len(files_on_disk) == 1
    assert files_on_disk[0].read_bytes() == payload

    # Deleting the first sibling MUST keep the physical file intact for the second.
    del1 = await auth_client.delete(
        f"/api/v1/library/datasets/{d1['id']}",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert del1.status_code == 204, del1.text
    assert len(_all_files_under(upload_dir)) == 1
    assert files_on_disk[0].exists()

    # Second sibling is still readable / inspectable without error.
    insp = await auth_client.get(
        f"/api/v1/library/datasets/{d2['id']}/inspect",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert insp.status_code == 200, insp.text
    assert insp.json()["columns"] == ["timestamp", "load_kw"]
    assert len(insp.json()["sample_rows"]) > 0

    # Deleting the last remaining sibling removes the physical file from disk.
    del2 = await auth_client.delete(
        f"/api/v1/library/datasets/{d2['id']}",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert del2.status_code == 204, del2.text
    assert len(_all_files_under(upload_dir)) == 0


@pytest.mark.asyncio
async def test_modified_upload_increments_version_and_inspect_lists_history(
    auth_client: AsyncClient,
    upload_dir: Path,
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload_v1 = _make_csv(days=3, offset=0.0)
    payload_v2 = _make_csv(days=4, offset=15.0)

    r1 = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "District Demand", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("demand_v1.csv", BytesIO(payload_v1), "text/csv")},
    )
    assert r1.status_code == 201, r1.text
    v1 = r1.json()
    assert v1["version"] == 1
    assert v1["previous_version_id"] is None

    r2 = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "District Demand", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("demand_v2.csv", BytesIO(payload_v2), "text/csv")},
    )
    assert r2.status_code == 201, r2.text
    v2 = r2.json()
    assert v2["version"] == 2
    assert v2["previous_version_id"] == v1["id"]
    assert v2["deduplicated"] is False
    assert v2["content_hash"] != v1["content_hash"]
    assert len(_all_files_under(upload_dir)) == 2

    versions_resp = await auth_client.get(
        f"/api/v1/library/datasets/{v2['id']}/versions",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert versions_resp.status_code == 200, versions_resp.text
    versions = versions_resp.json()
    assert [v["version"] for v in versions] == [1, 2]
    assert [v["id"] for v in versions] == [v1["id"], v2["id"]]
    assert versions[1]["previous_version_id"] == v1["id"]

    inspect_resp = await auth_client.get(
        f"/api/v1/library/datasets/{v2['id']}/inspect?rows=5",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert inspect_resp.status_code == 200, inspect_resp.text
    info = inspect_resp.json()
    assert info["version"] == 2
    assert info["version_count"] == 2
    assert info["content_hash"] == v2["content_hash"]
    assert info["columns"] == ["timestamp", "load_kw"]
    assert len(info["sample_rows"]) == 5
    assert info["row_count"] == 4 * 24
    assert info["validation"] is not None
    assert info["validation"]["ok"] is True
    assert info["in_use_by"] == []


@pytest.mark.asyncio
async def test_user_scoped_datasets_deduplication_and_versions(
    auth_client: AsyncClient,
    upload_dir: Path,
) -> None:
    payload_v1 = _make_csv(days=2, offset=1.0)
    payload_v2 = _make_csv(days=2, offset=5.0)

    r1 = await auth_client.post(
        "/api/v1/datasets",
        data={"name": "User Series", "category": "DEMAND"},
        files={"file": ("series.csv", BytesIO(payload_v1), "text/csv")},
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["version"] == 1
    assert d1["deduplicated"] is False

    # Same file uploaded again under a second name -> deduplicated, single file on disk
    r_dup = await auth_client.post(
        "/api/v1/datasets",
        data={"name": "User Series Alias", "category": "DEMAND"},
        files={"file": ("series_copy.csv", BytesIO(payload_v1), "text/csv")},
    )
    assert r_dup.status_code == 201, r_dup.text
    d_dup = r_dup.json()
    assert d_dup["deduplicated"] is True
    assert d_dup["file_path"] == d1["file_path"]
    assert len(_all_files_under(upload_dir)) == 1

    # Modified version under original name -> v2
    r2 = await auth_client.post(
        "/api/v1/datasets",
        data={"name": "User Series", "category": "DEMAND"},
        files={"file": ("series_v2.csv", BytesIO(payload_v2), "text/csv")},
    )
    assert r2.status_code == 201, r2.text
    d2 = r2.json()
    assert d2["version"] == 2
    assert d2["previous_version_id"] == d1["id"]

    versions = await auth_client.get(f"/api/v1/datasets/{d2['id']}/versions")
    assert versions.status_code == 200
    assert [v["version"] for v in versions.json()] == [1, 2]

    inspect = await auth_client.get(f"/api/v1/datasets/{d2['id']}/inspect?rows=3")
    assert inspect.status_code == 200
    assert inspect.json()["version"] == 2
    assert len(inspect.json()["sample_rows"]) == 3


# ── Safe removal: refuse when in use (409), allow with force=true ─────────────


@pytest.mark.asyncio
async def test_delete_in_use_dataset_refused_with_409_and_allowed_with_force(
    auth_client: AsyncClient,
    upload_dir: Path,
    stub_celery_delay: list[int],
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload = _make_csv(days=14)

    upload = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Protected Load", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("protected.csv", BytesIO(payload), "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    dataset = upload.json()

    # Bind dataset to a forecast task and trigger a run
    task_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Protected Forecast Task",
            "forecast_type": "electric_demand",
            "dataset_id": dataset["id"],
            "target_column": "load_kw",
            "timestamp_column": "timestamp",
        },
    )
    assert task_resp.status_code == 201, task_resp.text
    task_id = task_resp.json()["id"]

    run_resp = await auth_client.post(f"/api/v1/forecast-tasks/{task_id}/run")
    assert run_resp.status_code == 200, run_resp.text
    exp_id = run_resp.json()["experiment_id"]

    # Inspect reports active consumers
    inspect_resp = await auth_client.get(
        f"/api/v1/library/datasets/{dataset['id']}/inspect",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert inspect_resp.status_code == 200
    in_use = inspect_resp.json()["in_use_by"]
    ref_types = {(r["entity_type"], r["entity_id"]) for r in in_use}
    assert ("forecast_task", task_id) in ref_types
    assert ("experiment", exp_id) in ref_types

    # Plain DELETE MUST be refused with 409 Conflict listing references
    refused = await auth_client.delete(
        f"/api/v1/library/datasets/{dataset['id']}",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert refused.status_code == 409, refused.text
    detail: dict[str, Any] = refused.json()["detail"]
    assert detail["dataset_id"] == dataset["id"]
    refused_refs = {(r["entity_type"], r["entity_id"]) for r in detail["references"]}
    assert ("forecast_task", task_id) in refused_refs
    assert ("experiment", exp_id) in refused_refs
    # Physical file must still be untouched
    assert len(_all_files_under(upload_dir)) == 1

    # Explicit force=true MUST succeed and clean up the last blob reference
    forced = await auth_client.delete(
        f"/api/v1/library/datasets/{dataset['id']}?force=true",
        headers={"X-Workspace-ID": str(workspace_id)},
    )
    assert forced.status_code == 204, forced.text
    assert len(_all_files_under(upload_dir)) == 0

    # Forecast task still exists with dataset_id detached
    task_after = await auth_client.get(f"/api/v1/forecast-tasks/{task_id}")
    assert task_after.status_code == 200
    assert task_after.json()["dataset_id"] is None


# ── Run provenance: record dataset version & content_hash on runs ─────────────


@pytest.mark.asyncio
async def test_run_records_dataset_version_and_content_hash(
    auth_client: AsyncClient,
    upload_dir: Path,
    db: AsyncSession,
    stub_celery_delay: list[int],
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload_v1 = _make_csv(days=14, offset=0.0)
    payload_v2 = _make_csv(days=14, offset=25.0)

    r1 = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Provenance Load", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("prov_v1.csv", BytesIO(payload_v1), "text/csv")},
    )
    assert r1.status_code == 201
    r2 = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={"name": "Provenance Load", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("prov_v2.csv", BytesIO(payload_v2), "text/csv")},
    )
    assert r2.status_code == 201
    v2 = r2.json()
    assert v2["version"] == 2

    # 1. Via ForecastTask run
    task_resp = await auth_client.post(
        "/api/v1/forecast-tasks",
        json={
            "name": "Versioned Forecast",
            "forecast_type": "electric_demand",
            "dataset_id": v2["id"],
            "target_column": "load_kw",
            "timestamp_column": "timestamp",
        },
    )
    assert task_resp.status_code == 201, task_resp.text
    task_json = task_resp.json()
    assert task_json["historical_source"]["dataset_provenance"]["version"] == 2
    assert (
        task_json["historical_source"]["dataset_provenance"]["content_hash"]
        == v2["content_hash"]
    )

    run_resp = await auth_client.post(f"/api/v1/forecast-tasks/{task_json['id']}/run")
    assert run_resp.status_code == 200, run_resp.text
    exp_id = run_resp.json()["experiment_id"]

    exp_row = await db.get(Experiment, exp_id)
    assert exp_row is not None
    assert exp_row.forecast_run_config is not None
    assert exp_row.forecast_run_config["dataset_version"] == 2
    assert exp_row.forecast_run_config["dataset_content_hash"] == v2["content_hash"]
    assert exp_row.forecast_run_config["dataset_provenance"] == {
        "dataset_id": v2["id"],
        "name": "Provenance Load",
        "version": 2,
        "content_hash": v2["content_hash"],
        "file_path": v2["file_path"],
    }

    exp_api = await auth_client.get(f"/api/v1/experiments/{exp_id}")
    assert exp_api.status_code == 200
    assert exp_api.json()["dataset_provenance"] == {
        "dataset_id": v2["id"],
        "name": "Provenance Load",
        "version": 2,
        "content_hash": v2["content_hash"],
        "file_path": v2["file_path"],
    }

    # 2. Via direct POST /api/v1/experiments
    from app.services.engine_registry import list_engines

    engine_id = list_engines()[0].id
    direct_exp = await auth_client.post(
        "/api/v1/experiments",
        json={
            "name": "Direct Versioned Run",
            "engine_id": engine_id,
            "service": "forecasting",
            "dataset_id": v2["id"],
            "target_column": "load_kw",
            "algorithm_ids": ["lstm"],
            "kpi_ids": ["rmse"],
        },
    )
    assert direct_exp.status_code == 201, direct_exp.text
    direct_data = direct_exp.json()
    assert direct_data["dataset_provenance"] is not None
    assert direct_data["dataset_provenance"]["version"] == 2
    assert direct_data["dataset_provenance"]["content_hash"] == v2["content_hash"]


# ── Tenant isolation & IDOR protection ────────────────────────────────────────


@pytest.mark.asyncio
async def test_cross_workspace_and_cross_user_dataset_access_rejected(
    auth_client: AsyncClient,
    upload_dir: Path,
    stub_celery_delay: list[int],
) -> None:
    ws_a_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload = _make_csv(days=2)

    ws_upload = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(ws_a_id)},
        data={"name": "Tenant A Secret", "file_type": "CSV", "category": "DEMAND"},
        files={"file": ("secret.csv", BytesIO(payload), "text/csv")},
    )
    assert ws_upload.status_code == 201
    ws_dataset_id = ws_upload.json()["id"]

    user_upload = await auth_client.post(
        "/api/v1/datasets",
        data={"name": "User A Private", "category": "DEMAND"},
        files={"file": ("private.csv", BytesIO(payload), "text/csv")},
    )
    assert user_upload.status_code == 201
    user_dataset_id = user_upload.json()["id"]

    other_client = await _register_second_client()
    try:
        ws_b_id = (await other_client.get("/api/v1/workspaces")).json()[0]["id"]
        assert ws_b_id != ws_a_id

        # Cross-workspace attempts using User B's workspace -> 404
        for method, path in (
            ("GET", f"/api/v1/library/datasets/{ws_dataset_id}"),
            ("GET", f"/api/v1/library/datasets/{ws_dataset_id}/versions"),
            ("GET", f"/api/v1/library/datasets/{ws_dataset_id}/inspect"),
            ("DELETE", f"/api/v1/library/datasets/{ws_dataset_id}"),
        ):
            resp = await other_client.request(
                method,
                path,
                headers={"X-Workspace-ID": str(ws_b_id)},
            )
            assert resp.status_code == 404, (method, path, resp.status_code, resp.text)

        # Spoofing User A's workspace header -> 403
        spoof = await other_client.get(
            f"/api/v1/library/datasets/{ws_dataset_id}/inspect",
            headers={"X-Workspace-ID": str(ws_a_id)},
        )
        assert spoof.status_code in (403, 404), spoof.text

        # Cross-user attempts on /api/v1/datasets -> 403
        for method, path in (
            ("GET", f"/api/v1/datasets/{user_dataset_id}"),
            ("GET", f"/api/v1/datasets/{user_dataset_id}/versions"),
            ("GET", f"/api/v1/datasets/{user_dataset_id}/inspect"),
            ("DELETE", f"/api/v1/datasets/{user_dataset_id}"),
        ):
            resp = await other_client.request(method, path)
            assert resp.status_code == 403, (method, path, resp.status_code, resp.text)

        # Cross-user attempt to run an experiment using User A's dataset -> 403
        from app.services.engine_registry import list_engines

        engine_id = list_engines()[0].id
        stolen_run = await other_client.post(
            "/api/v1/experiments",
            json={
                "name": "IDOR Run",
                "engine_id": engine_id,
                "service": "forecasting",
                "dataset_id": ws_dataset_id,
                "target_column": "load_kw",
                "algorithm_ids": ["lstm"],
                "kpi_ids": ["rmse"],
            },
        )
        assert stolen_run.status_code in (403, 404), stolen_run.text
    finally:
        await other_client.aclose()


# ── Regression tests: workspace revocation, role downgrade, shared schedules ──


@pytest.mark.asyncio
async def test_removed_workspace_member_cannot_access_or_delete_uploaded_dataset(
    auth_client: AsyncClient,
    upload_dir: Path,
    db: AsyncSession,
    stub_celery_delay: list[int],
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload_v1 = _make_csv(days=3, offset=0.0)
    payload_v2 = _make_csv(days=3, offset=10.0)

    member_client = await _register_second_client()
    try:
        member_me = await member_client.get("/api/v1/auth/me")
        assert member_me.status_code == 200, member_me.text
        member_user_id = int(member_me.json()["id"])

        await workspace_repository.add_member(
            db, workspace_id, member_user_id, WorkspaceRole.MEMBER
        )

        # Member uploads v1 to the shared workspace; owner uploads v2.
        upload_v1 = await member_client.post(
            "/api/v1/library/datasets",
            headers={"X-Workspace-ID": str(workspace_id)},
            data={
                "name": "Shared Workspace Load",
                "file_type": "CSV",
                "category": "DEMAND",
            },
            files={"file": ("shared_v1.csv", BytesIO(payload_v1), "text/csv")},
        )
        assert upload_v1.status_code == 201, upload_v1.text
        dataset_id = int(upload_v1.json()["id"])

        upload_v2 = await auth_client.post(
            "/api/v1/library/datasets",
            headers={"X-Workspace-ID": str(workspace_id)},
            data={
                "name": "Shared Workspace Load",
                "file_type": "CSV",
                "category": "DEMAND",
            },
            files={"file": ("shared_v2.csv", BytesIO(payload_v2), "text/csv")},
        )
        assert upload_v2.status_code == 201, upload_v2.text

        # Sanity check: active member sees and reads their uploaded dataset.
        listed_before = await member_client.get("/api/v1/datasets")
        assert listed_before.status_code == 200
        assert dataset_id in {d["id"] for d in listed_before.json()}

        # Owner removes the member from the workspace.
        remove_resp = await auth_client.delete(
            f"/api/v1/workspaces/{workspace_id}/members/{member_user_id}"
        )
        assert remove_resp.status_code == 204, remove_resp.text

        # Removed member must NOT see the workspace dataset in /api/v1/datasets.
        listed_after = await member_client.get("/api/v1/datasets")
        assert listed_after.status_code == 200
        assert dataset_id not in {d["id"] for d in listed_after.json()}

        # Removed member is blocked from all /api/v1/datasets operations (including force delete).
        for method, path in (
            ("GET", f"/api/v1/datasets/{dataset_id}"),
            ("GET", f"/api/v1/datasets/{dataset_id}/versions"),
            ("GET", f"/api/v1/datasets/{dataset_id}/inspect"),
            ("GET", f"/api/v1/datasets/{dataset_id}/preview"),
            ("GET", f"/api/v1/datasets/{dataset_id}/download"),
            ("DELETE", f"/api/v1/datasets/{dataset_id}"),
            ("DELETE", f"/api/v1/datasets/{dataset_id}?force=true"),
        ):
            resp = await member_client.request(method, path)
            assert resp.status_code == 403, (method, path, resp.status_code, resp.text)

        # Removed member is also blocked from referencing the dataset in runs or tasks.
        from app.services.engine_registry import list_engines

        engine_id = list_engines()[0].id
        run_resp = await member_client.post(
            "/api/v1/experiments",
            json={
                "name": "Revoked Member Run",
                "engine_id": engine_id,
                "service": "forecasting",
                "dataset_id": dataset_id,
                "target_column": "load_kw",
                "algorithm_ids": ["lstm"],
                "kpi_ids": ["rmse"],
            },
        )
        assert run_resp.status_code == 403, run_resp.text

        task_resp = await member_client.post(
            "/api/v1/forecast-tasks",
            json={
                "name": "Revoked Member Task",
                "forecast_type": "electric_demand",
                "dataset_id": dataset_id,
                "target_column": "load_kw",
                "timestamp_column": "timestamp",
            },
        )
        assert task_resp.status_code == 403, task_resp.text

        # Dataset and its backing files remain intact for the workspace owner.
        still_there = await auth_client.get(
            f"/api/v1/library/datasets/{dataset_id}/inspect",
            headers={"X-Workspace-ID": str(workspace_id)},
        )
        assert still_there.status_code == 200, still_there.text
        assert len(_all_files_under(upload_dir)) == 2
    finally:
        await member_client.aclose()


@pytest.mark.asyncio
async def test_demoted_workspace_viewer_cannot_delete_uploaded_dataset(
    auth_client: AsyncClient,
    upload_dir: Path,
    db: AsyncSession,
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload = _make_csv(days=2)

    member_client = await _register_second_client()
    try:
        member_me = await member_client.get("/api/v1/auth/me")
        assert member_me.status_code == 200, member_me.text
        member_user_id = int(member_me.json()["id"])

        await workspace_repository.add_member(
            db, workspace_id, member_user_id, WorkspaceRole.MEMBER
        )

        upload = await member_client.post(
            "/api/v1/library/datasets",
            headers={"X-Workspace-ID": str(workspace_id)},
            data={"name": "Viewer Protected", "file_type": "CSV", "category": "DEMAND"},
            files={"file": ("viewer.csv", BytesIO(payload), "text/csv")},
        )
        assert upload.status_code == 201, upload.text
        dataset_id = int(upload.json()["id"])

        # Owner demotes member to VIEWER.
        demote_resp = await auth_client.patch(
            f"/api/v1/workspaces/{workspace_id}/members/{member_user_id}",
            json={"role": "VIEWER"},
        )
        assert demote_resp.status_code == 200, demote_resp.text

        # Demoted VIEWER may still read/inspect/list versions.
        for path in (
            f"/api/v1/datasets/{dataset_id}",
            f"/api/v1/datasets/{dataset_id}/versions",
            f"/api/v1/datasets/{dataset_id}/inspect",
        ):
            read_resp = await member_client.get(path)
            assert read_resp.status_code == 200, (path, read_resp.status_code)

        # Demoted VIEWER MUST be blocked from deleting via both /datasets and /library/datasets.
        for path, headers in (
            (f"/api/v1/datasets/{dataset_id}", {}),
            (f"/api/v1/datasets/{dataset_id}?force=true", {}),
            (
                f"/api/v1/library/datasets/{dataset_id}",
                {"X-Workspace-ID": str(workspace_id)},
            ),
            (
                f"/api/v1/library/datasets/{dataset_id}?force=true",
                {"X-Workspace-ID": str(workspace_id)},
            ),
        ):
            del_resp = await member_client.delete(path, headers=headers)
            assert del_resp.status_code == 403, (
                path,
                del_resp.status_code,
                del_resp.text,
            )

        # Backing blob must still exist on disk.
        assert len(_all_files_under(upload_dir)) == 1
    finally:
        await member_client.aclose()


@pytest.mark.asyncio
async def test_safe_delete_detects_other_workspace_members_experiment_schedule(
    auth_client: AsyncClient,
    upload_dir: Path,
    db: AsyncSession,
) -> None:
    workspace_id = (await auth_client.get("/api/v1/workspaces")).json()[0]["id"]
    payload = _make_csv(days=3)

    upload = await auth_client.post(
        "/api/v1/library/datasets",
        headers={"X-Workspace-ID": str(workspace_id)},
        data={
            "name": "Scheduled Shared Load",
            "file_type": "CSV",
            "category": "DEMAND",
        },
        files={"file": ("scheduled.csv", BytesIO(payload), "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    dataset_id = int(upload.json()["id"])

    member_client = await _register_second_client()
    outsider_client = await _register_second_client()
    try:
        member_id = int((await member_client.get("/api/v1/auth/me")).json()["id"])
        outsider_id = int((await outsider_client.get("/api/v1/auth/me")).json()["id"])

        await workspace_repository.add_member(
            db, workspace_id, member_id, WorkspaceRole.MEMBER
        )

        # Another workspace member owns a schedule referencing the shared dataset.
        member_sched = ExperimentSchedule(
            owner_id=member_id,
            name="Nightly Member Forecast",
            template_config={"dataset_id": dataset_id, "service": "forecasting"},
            interval_seconds=3600,
            enabled=True,
        )
        # Unrelated outsider outside the workspace must not leak or block deletion.
        outsider_sched = ExperimentSchedule(
            owner_id=outsider_id,
            name="Outsider Spoof Schedule",
            template_config={"dataset_id": dataset_id, "service": "forecasting"},
            interval_seconds=3600,
            enabled=True,
        )
        db.add_all([member_sched, outsider_sched])
        await db.commit()
        await db.refresh(member_sched)
        await db.refresh(outsider_sched)

        # Inspect reports the workspace member's schedule, not the outsider's.
        inspect_resp = await auth_client.get(
            f"/api/v1/library/datasets/{dataset_id}/inspect",
            headers={"X-Workspace-ID": str(workspace_id)},
        )
        assert inspect_resp.status_code == 200, inspect_resp.text
        in_use_keys = {
            (r["entity_type"], r["entity_id"]) for r in inspect_resp.json()["in_use_by"]
        }
        assert ("experiment_schedule", member_sched.id) in in_use_keys
        assert ("experiment_schedule", outsider_sched.id) not in in_use_keys

        # Safe delete MUST refuse with 409 Conflict and preserve the blob.
        refused_lib = await auth_client.delete(
            f"/api/v1/library/datasets/{dataset_id}",
            headers={"X-Workspace-ID": str(workspace_id)},
        )
        assert refused_lib.status_code == 409, refused_lib.text
        refused_refs = {
            (r["entity_type"], r["entity_id"])
            for r in refused_lib.json()["detail"]["references"]
        }
        assert ("experiment_schedule", member_sched.id) in refused_refs
        assert ("experiment_schedule", outsider_sched.id) not in refused_refs
        assert len(_all_files_under(upload_dir)) == 1

        # Safe delete via /api/v1/datasets also refuses with 409 Conflict.
        refused_user = await auth_client.delete(f"/api/v1/datasets/{dataset_id}")
        assert refused_user.status_code == 409, refused_user.text
        assert len(_all_files_under(upload_dir)) == 1

        # Explicit force=true succeeds and unlinks the physical blob.
        forced = await auth_client.delete(
            f"/api/v1/library/datasets/{dataset_id}?force=true",
            headers={"X-Workspace-ID": str(workspace_id)},
        )
        assert forced.status_code == 204, forced.text
        assert len(_all_files_under(upload_dir)) == 0
    finally:
        await member_client.aclose()
        await outsider_client.aclose()
