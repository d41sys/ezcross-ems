"""Unified job contract endpoints (Issue #18).

Routes
------
POST /jobs                  201  start a new calculation job
GET  /jobs                  200  list jobs for the current user / workspace
GET  /jobs/{job_id}         200  inspect a single job
GET  /jobs/{job_id}/events  200  SSE progress stream (header-auth only; rejects query tokens)
POST /jobs/{job_id}/cancel  200  idempotently cancel a job
POST /jobs/{job_id}/retry   201  retry a failed or cancelled job
"""

from __future__ import annotations

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.job import (
    JobCancelResponse,
    JobKind,
    JobListResponse,
    JobResponse,
    JobRetryResponse,
    JobStartRequest,
    JobStatus,
)
from app.services.job_service import (
    JobNotFoundError,
    JobService,
    JobStateError,
    JobWorkspaceAccessError,
    get_default_job_service,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])

_FORBIDDEN_QUERY_TOKEN_KEYS = frozenset(
    {"token", "access_token", "jwt", "bearer", "authorization"}
)
_TOKEN_IN_URL_DETAIL = (
    "Access tokens must be sent in the Authorization header, never in the URL"
)


def get_job_service() -> JobService:
    """FastAPI dependency returning the active ``JobService`` instance."""
    return get_default_job_service()


def _reject_query_token(request: Request) -> None:
    """Explicitly reject access tokens passed in URL query parameters."""
    lowered_keys = {key.lower() for key in request.query_params.keys()}
    if lowered_keys & _FORBIDDEN_QUERY_TOKEN_KEYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_TOKEN_IN_URL_DETAIL,
        )


def _resolve_workspace_id(
    explicit_workspace_id: int | None,
    header_workspace_id: int | None,
) -> int | None:
    if (
        explicit_workspace_id is not None
        and header_workspace_id is not None
        and explicit_workspace_id != header_workspace_id
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="workspace_id does not match X-Workspace-ID header",
        )
    return (
        explicit_workspace_id
        if explicit_workspace_id is not None
        else header_workspace_id
    )


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def start_job_endpoint(
    payload: JobStartRequest,
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobResponse:
    """Start a new asynchronous calculation job."""
    workspace_id = _resolve_workspace_id(payload.workspace_id, x_workspace_id)
    try:
        return await job_service.start_job(
            user_id=current_user.id,
            kind=payload.kind,
            workspace_id=workspace_id,
            target_id=payload.target_id,
            payload=payload.payload,
            trigger=payload.trigger,
            schedule_id=payload.schedule_id,
            name=payload.name,
            db=db,
        )
    except JobStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except JobWorkspaceAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc


@router.get("", response_model=JobListResponse)
async def list_jobs_endpoint(
    workspace_id: int | None = Query(default=None, ge=1),
    kind: JobKind | None = Query(default=None),
    job_status: JobStatus | None = Query(default=None, alias="status"),
    schedule_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobListResponse:
    """List jobs owned by the authenticated user (optionally scoped by workspace)."""
    resolved_workspace_id = _resolve_workspace_id(workspace_id, x_workspace_id)
    return await job_service.list_jobs(
        user_id=current_user.id,
        workspace_id=resolved_workspace_id,
        kind=kind,
        status=job_status,
        schedule_id=schedule_id,
        limit=limit,
        offset=offset,
    )


@router.get("/{job_id}", response_model=JobResponse)
async def get_job_endpoint(
    job_id: str,
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobResponse:
    """Inspect a single job owned by the current user."""
    try:
        return await job_service.get_job(
            job_id=job_id,
            user_id=current_user.id,
            workspace_id=x_workspace_id,
        )
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        ) from exc


@router.get(
    "/{job_id}/events",
    dependencies=[Depends(_reject_query_token)],
)
async def stream_job_events_endpoint(
    job_id: str,
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> StreamingResponse:
    """Stream live job progress via Server-Sent Events using header auth only."""
    user_id = current_user.id
    # The stream reads the job store only. It must not keep a database connection for hours.
    await db.rollback()
    try:
        await job_service.get_job(
            job_id=job_id,
            user_id=user_id,
            workspace_id=x_workspace_id,
        )
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        ) from exc

    return StreamingResponse(
        job_service.stream_events(
            job_id=job_id,
            user_id=user_id,
            workspace_id=x_workspace_id,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/{job_id}/cancel", response_model=JobCancelResponse)
async def cancel_job_endpoint(
    job_id: str,
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobCancelResponse:
    """Idempotently cancel a queued or running job."""
    try:
        return await job_service.cancel_job(
            job_id=job_id,
            user_id=current_user.id,
            workspace_id=x_workspace_id,
            db=db,
        )
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        ) from exc


@router.post(
    "/{job_id}/retry",
    response_model=JobRetryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def retry_job_endpoint(
    job_id: str,
    x_workspace_id: int | None = Header(default=None, alias="X-Workspace-ID"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    job_service: JobService = Depends(get_job_service),
) -> JobRetryResponse:
    """Retry a failed or cancelled job."""
    try:
        return await job_service.retry_job(
            job_id=job_id,
            user_id=current_user.id,
            workspace_id=x_workspace_id,
            db=db,
        )
    except JobNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        ) from exc
    except JobWorkspaceAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except JobStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
