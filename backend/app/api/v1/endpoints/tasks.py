from fastapi import APIRouter, Depends

from app.core.deps import get_current_user
from app.models.user import User

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("/{task_id}/status")
async def get_task_status(
    task_id: str,
    _current_user: User = Depends(get_current_user),
) -> dict[str, object]:
    from app.tasks.celery_app import celery_app

    result = celery_app.AsyncResult(task_id)
    return {
        "task_id": task_id,
        "state": result.state,
        "meta": result.info if result.state == "PROGRESS" else None,
        "result": result.result if result.ready() else None,
    }
