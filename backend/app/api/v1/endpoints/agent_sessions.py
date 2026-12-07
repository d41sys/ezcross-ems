"""Harness session audit copy: append-only, owner-only.

Thin handlers; logic lives in AgentSessionService / SessionAuditService.
There is deliberately no update or delete route.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Path, Query

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.agent import (
    AppendEntriesRequest,
    AppendEntriesResponse,
    SessionEntryOut,
    SessionSummary,
)
from app.services.agent_session_service import (
    AgentSessionService,
    get_agent_session_service,
)

router = APIRouter(prefix="/agent", tags=["agent"])

SessionId = Path(min_length=1, max_length=128)


@router.get("/sessions", response_model=list[SessionSummary])
async def list_sessions_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    service: AgentSessionService = Depends(get_agent_session_service),
    current_user: User = Depends(get_current_user),
) -> list[SessionSummary]:
    """Summaries of the caller's audited sessions, most recent first."""
    return await service.list_sessions(current_user.id, limit)


@router.post(
    "/sessions/{session_id}/entries",
    response_model=AppendEntriesResponse,
)
async def append_session_entries_endpoint(
    payload: AppendEntriesRequest,
    session_id: str = SessionId,
    x_ezc_server_secret: str | None = Header(default=None, alias="X-EZC-Server-Secret"),
    service: AgentSessionService = Depends(get_agent_session_service),
    current_user: User = Depends(get_current_user),
) -> AppendEntriesResponse:
    """Append entries idempotently; ``origin`` is ``server`` only with the secret."""
    return await service.append_entries(
        current_user.id,
        session_id,
        payload,
        server_secret=x_ezc_server_secret,
    )


@router.get("/sessions/{session_id}", response_model=SessionSummary)
async def get_session_endpoint(
    session_id: str = SessionId,
    service: AgentSessionService = Depends(get_agent_session_service),
    current_user: User = Depends(get_current_user),
) -> SessionSummary:
    return await service.get_session(current_user.id, session_id)


@router.get("/sessions/{session_id}/entries", response_model=list[SessionEntryOut])
async def list_session_entries_endpoint(
    session_id: str = SessionId,
    after_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=1000),
    service: AgentSessionService = Depends(get_agent_session_service),
    current_user: User = Depends(get_current_user),
) -> list[SessionEntryOut]:
    return await service.list_session_entries(
        current_user.id, session_id, after_seq, limit
    )
