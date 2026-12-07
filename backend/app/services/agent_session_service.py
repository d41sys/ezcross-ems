"""Endpoint orchestration service for append-only agent session audit logs."""

from __future__ import annotations

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import server_secret_matches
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


class AgentSessionService:
    """Coordinates owner-scoped agent session audit queries and commits."""

    def __init__(
        self,
        db: AsyncSession,
        audit_service: SessionAuditService | None = None,
    ) -> None:
        self._db = db
        self._audit = (
            audit_service if audit_service is not None else SessionAuditService(db)
        )

    async def list_sessions(
        self,
        user_id: int,
        limit: int,
    ) -> list[SessionSummary]:
        """Return summaries of the user's audited sessions, most recent first."""
        return await self._audit.list_sessions(user_id, limit)

    async def append_entries(
        self,
        user_id: int,
        session_id: str,
        payload: AppendEntriesRequest,
        *,
        server_secret: str | None = None,
    ) -> AppendEntriesResponse:
        """Append entries idempotently and commit the transaction."""
        result = await self._audit.append(
            user_id,
            session_id,
            payload,
            from_server=server_secret_matches(server_secret),
        )
        await self._db.commit()
        return result

    async def get_session(
        self,
        user_id: int,
        session_id: str,
    ) -> SessionSummary:
        """Return summary for a user-owned session or raise 404."""
        try:
            return await self._audit.get_summary(user_id, session_id)
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found",
            ) from exc

    async def list_session_entries(
        self,
        user_id: int,
        session_id: str,
        after_seq: int,
        limit: int,
    ) -> list[SessionEntryOut]:
        """Return ordered entries for a user-owned session or raise 404."""
        try:
            return await self._audit.list_entries(user_id, session_id, after_seq, limit)
        except SessionNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found",
            ) from exc


def get_agent_session_service(
    db: AsyncSession = Depends(get_db),
) -> AgentSessionService:
    """FastAPI dependency provider for AgentSessionService."""
    return AgentSessionService(db)
