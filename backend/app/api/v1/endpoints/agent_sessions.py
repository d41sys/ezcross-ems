"""Harness session audit copy: append-only, owner-only.

Thin handlers; logic lives in SessionAuditService. There is deliberately no
update or delete route.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import server_secret_matches
from app.models.user import User
from app.schemas.agent import (
    AppendEntriesRequest,
    AppendEntriesResponse,
    SessionEntryOut,
    SessionSummary,
)
from app.services.agent.session_audit_service import (
    SessionAuditService,
    SessionNotFoundError,
)

router = APIRouter(prefix="/agent", tags=["agent"])

SessionId = Path(min_length=1, max_length=128)


@router.get("/sessions", response_model=list[SessionSummary])
async def list_sessions_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[SessionSummary]:
    """Summaries of the caller's audited sessions, most recent first."""
    return await SessionAuditService(db).list_sessions(current_user.id, limit)


@router.post(
    "/sessions/{session_id}/entries",
    response_model=AppendEntriesResponse,
)
async def append_session_entries_endpoint(
    payload: AppendEntriesRequest,
    session_id: str = SessionId,
    x_ezc_server_secret: str | None = Header(default=None, alias="X-EZC-Server-Secret"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AppendEntriesResponse:
    """Append entries idempotently; ``origin`` is ``server`` only with the secret."""
    result = await SessionAuditService(db).append(
        current_user.id,
        session_id,
        payload,
        from_server=server_secret_matches(x_ezc_server_secret),
    )
    await db.commit()
    return result


@router.get("/sessions/{session_id}", response_model=SessionSummary)
async def get_session_endpoint(
    session_id: str = SessionId,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SessionSummary:
    try:
        return await SessionAuditService(db).get_summary(current_user.id, session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
        ) from exc


@router.get("/sessions/{session_id}/entries", response_model=list[SessionEntryOut])
async def list_session_entries_endpoint(
    session_id: str = SessionId,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[SessionEntryOut]:
    try:
        return await SessionAuditService(db).list_entries(
            current_user.id, session_id, after_seq, limit
        )
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
        ) from exc
