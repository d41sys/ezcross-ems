"""Backward-compatible task status endpoint routed through JobService."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.v1.endpoints.jobs import get_job_service
from app.core.deps import get_current_user
from app.models.user import User
from app.services.job_service import JobNotFoundError, JobService

router = APIRouter(prefix="/tasks", tags=["tasks"])

_MAX_TASK_ID_LENGTH = 128


def _validate_task_id(task_id: str) -> None:
    """Reject empty, overly long, or control-character task identifiers."""
    if (
        not task_id.strip()
        or len(task_id) > _MAX_TASK_ID_LENGTH
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in task_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid task_id",
        )


@router.get("/{task_id}/status")
async def get_task_status(
    task_id: str,
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> dict[str, object]:
    """Return task status strictly for tracked jobs owned by the caller."""
    _validate_task_id(task_id)
    try:
        job = await job_service.get_job_by_task_or_job_id(task_id, current_user.id)
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        ) from exc

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )

    return job_service.format_celery_task_status(job, task_id)
