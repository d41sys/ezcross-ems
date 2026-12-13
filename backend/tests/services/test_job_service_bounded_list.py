"""Tests for bounded pagination and semaphore-capped Celery sync in JobService.list_jobs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.schemas.job import JobKind, JobResponse, JobStatus, JobTrigger
from app.services.job_service import _LIST_SYNC_CONCURRENCY, JobService
from app.services.job_store import InMemoryJobStore


class SpyJobStore(InMemoryJobStore):
    """In-memory store that records ``list_for_user`` pagination arguments."""

    def __init__(self) -> None:
        super().__init__()
        self.list_calls: list[dict[str, Any]] = []

    async def list_for_user(
        self,
        user_id: int,
        *,
        workspace_id: int | None = None,
        kind: JobKind | None = None,
        status: JobStatus | None = None,
        schedule_id: int | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[JobResponse], int]:
        self.list_calls.append(
            {
                "user_id": user_id,
                "workspace_id": workspace_id,
                "kind": kind,
                "status": status,
                "schedule_id": schedule_id,
                "limit": limit,
                "offset": offset,
            }
        )
        return await super().list_for_user(
            user_id,
            workspace_id=workspace_id,
            kind=kind,
            status=status,
            schedule_id=schedule_id,
            limit=limit,
            offset=offset,
        )


def _make_job(
    idx: int,
    *,
    user_id: int = 7,
    status: JobStatus = JobStatus.RUNNING,
    celery_task_id: str | None = None,
    base_time: datetime,
) -> JobResponse:
    ts = base_time + timedelta(seconds=idx)
    return JobResponse(
        job_id=f"job-{idx:03d}",
        celery_task_id=celery_task_id,
        kind=JobKind.SIMULATION,
        status=status,
        trigger=JobTrigger.API,
        user_id=user_id,
        workspace_id=1,
        target_id=idx,
        schedule_id=None,
        name=f"Simulation {idx}",
        progress_pct=100 if status == JobStatus.COMPLETED else 10,
        stage="done" if status == JobStatus.COMPLETED else "running",
        message=None,
        retry_count=0,
        parent_job_id=None,
        payload={},
        result=None,
        error=None,
        created_at=ts,
        updated_at=ts,
        started_at=ts,
        finished_at=ts if status == JobStatus.COMPLETED else None,
    )


@pytest.mark.asyncio
async def test_list_jobs_pushes_pagination_to_store_when_status_is_none() -> None:
    """When status is None, list_jobs passes limit/offset to store and syncs only the page."""
    store = SpyJobStore()
    inspected: list[str] = []
    base = datetime.now(UTC) - timedelta(minutes=10)

    for i in range(25):
        await store.save(
            _make_job(
                i,
                status=JobStatus.QUEUED,
                celery_task_id=f"celery-{i:03d}",
                base_time=base,
            )
        )

    def _inspector(task_id: str) -> dict[str, Any]:
        inspected.append(task_id)
        return {"state": "PROGRESS", "info": {"percent": 40, "stage": "solving"}}

    service = JobService(store=store, inspector=_inspector)
    result = await service.list_jobs(user_id=7, workspace_id=1, limit=5, offset=10)

    assert result.total == 25
    assert len(result.items) == 5
    # Descending created_at order: indices 24..0 -> offset 10..14 are indices 14, 13, 12, 11, 10.
    assert [item.job_id for item in result.items] == [
        f"job-{i:03d}" for i in range(14, 9, -1)
    ]
    assert all(item.status == JobStatus.RUNNING for item in result.items)
    assert all(item.progress_pct == 40 for item in result.items)

    # Store received the exact pagination slice instead of limit=None.
    assert len(store.list_calls) == 1
    assert store.list_calls[0]["limit"] == 5
    assert store.list_calls[0]["offset"] == 10
    assert store.list_calls[0]["status"] is None

    # Only the 5 jobs on the requested page were synced via Celery.
    assert len(inspected) == 5
    assert set(inspected) == {f"celery-{i:03d}" for i in range(10, 15)}


@pytest.mark.asyncio
async def test_list_jobs_caps_concurrent_celery_syncs_with_semaphore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent Celery syncs are bounded by asyncio.Semaphore(8) and preserve ordering."""
    store = SpyJobStore()
    base = datetime.now(UTC) - timedelta(minutes=10)

    for i in range(24):
        await store.save(
            _make_job(
                i,
                status=JobStatus.QUEUED,
                celery_task_id=f"celery-{i:03d}",
                base_time=base,
            )
        )

    service = JobService(store=store)
    active = 0
    peak_active = 0
    synced_ids: list[str] = []

    async def _fake_sync(job: JobResponse) -> JobResponse:
        nonlocal active, peak_active
        active += 1
        peak_active = max(peak_active, active)
        synced_ids.append(job.job_id)
        try:
            await asyncio.sleep(0.01)
        finally:
            active -= 1
        return job.model_copy(update={"status": JobStatus.RUNNING, "progress_pct": 55})

    monkeypatch.setattr(service, "_sync_from_celery", _fake_sync)

    result = await service.list_jobs(user_id=7, limit=24, offset=0)

    assert result.total == 24
    assert len(result.items) == 24
    assert len(synced_ids) == 24
    assert peak_active <= _LIST_SYNC_CONCURRENCY
    assert peak_active > 1
    assert [item.job_id for item in result.items] == [
        f"job-{i:03d}" for i in range(23, -1, -1)
    ]


@pytest.mark.asyncio
async def test_list_jobs_with_status_filter_syncs_under_semaphore_and_filters_accurately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a status filter, transitions from Celery sync are reflected and capped at <= 8 concurrent calls."""
    store = SpyJobStore()
    base = datetime.now(UTC) - timedelta(minutes=10)

    # 16 queued jobs with Celery IDs (half will transition to COMPLETED during sync) + 4 already COMPLETED.
    for i in range(16):
        await store.save(
            _make_job(
                i,
                status=JobStatus.QUEUED,
                celery_task_id=f"celery-{i:03d}",
                base_time=base,
            )
        )
    for i in range(16, 20):
        await store.save(
            _make_job(
                i,
                status=JobStatus.COMPLETED,
                celery_task_id=f"celery-{i:03d}",
                base_time=base,
            )
        )

    service = JobService(store=store)
    active = 0
    peak_active = 0
    synced_count = 0

    async def _fake_sync(job: JobResponse) -> JobResponse:
        nonlocal active, peak_active, synced_count
        active += 1
        peak_active = max(peak_active, active)
        synced_count += 1
        try:
            await asyncio.sleep(0.01)
        finally:
            active -= 1
        idx = int(job.job_id.split("-")[1])
        if idx % 2 == 0:
            return job.model_copy(
                update={"status": JobStatus.COMPLETED, "progress_pct": 100}
            )
        return job.model_copy(update={"status": JobStatus.RUNNING, "progress_pct": 30})

    monkeypatch.setattr(service, "_sync_from_celery", _fake_sync)

    result = await service.list_jobs(
        user_id=7,
        status=JobStatus.COMPLETED,
        limit=5,
        offset=2,
    )

    # 4 already-completed (19, 18, 17, 16) + 8 newly-completed even indices (14, 12, 10, 8, 6, 4, 2, 0) = 12 total.
    assert result.total == 12
    assert len(result.items) == 5
    assert [item.job_id for item in result.items] == [
        "job-017",
        "job-016",
        "job-014",
        "job-012",
        "job-010",
    ]
    # Already-terminal jobs (16..19) were not sent through _sync_from_celery.
    assert synced_count == 16
    assert peak_active <= _LIST_SYNC_CONCURRENCY
    assert peak_active > 1
