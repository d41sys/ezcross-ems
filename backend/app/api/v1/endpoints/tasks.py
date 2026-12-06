"""Backward-compatible task status endpoint routed through JobService."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.v1.endpoints.jobs import get_job_service
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.job import JobStatus
from app.services.job_service import JobNotFoundError, JobService

router = APIRouter(prefix="/tasks", tags=["tasks"])

_JOB_STATUS_TO_CELERY_STATE: dict[JobStatus, str] = {
    JobStatus.QUEUED: "PENDING",
    JobStatus.RUNNING: "PROGRESS",
    JobStatus.COMPLETED: "SUCCESS",
    JobStatus.FAILED: "FAILURE",
    JobStatus.CANCELLED: "REVOKED",
}


@router.get("/{task_id}/status")
async def get_task_status(
    task_id: str,
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> dict[str, object]:
    """Return task status, enforcing ownership when tracked by JobService."""
    try:
        job = await job_service.get_job_by_task_or_job_id(task_id, current_user.id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        ) from exc

    if job is not None:
        state = _JOB_STATUS_TO_CELERY_STATE.get(job.status, "PENDING")
        meta: dict[str, object] | None = (
            {
                "percent": job.progress_pct,
                "stage": job.stage,
                "message": job.message,
            }
            if job.status == JobStatus.RUNNING
            else None
        )
        result_payload: object = (
            job.result
            if job.status == JobStatus.COMPLETED
            else ({"error": job.error} if job.status == JobStatus.FAILED else None)
        )
        return {
            "task_id": task_id,
            "job_id": job.job_id,
            "status": job.status.value,
            "state": state,
            "meta": meta,
            "result": result_payload,
        }

    from app.tasks.celery_app import celery_app

    result = celery_app.AsyncResult(task_id)
    return {
        "task_id": task_id,
        "state": result.state,
        "meta": result.info if result.state == "PROGRESS" else None,
        "result": result.result if result.ready() else None,
    }
