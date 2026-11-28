"""Business logic for the harness session audit copy."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentSessionEntry
from app.repositories import agent_session_repository as repo
from app.schemas.agent import (
    AppendEntriesRequest,
    AppendEntriesResponse,
    SessionEntryOut,
    SessionOutcomeOut,
    SessionSummary,
)


class SessionNotFoundError(LookupError):
    """No stored entries for this user and session id."""


def _summary(
    stats: repo.SessionStats, outcome: AgentSessionEntry | None
) -> SessionSummary:
    return SessionSummary(
        session_id=stats.session_id,
        started_at=stats.started_at,
        entry_count=stats.entry_count,
        last_seq=stats.last_seq,
        last_entry_at=stats.last_entry_at,
        last_outcome=(
            SessionOutcomeOut(
                seq=outcome.seq,
                entry_ts=outcome.entry_ts,
                data=outcome.payload.get("data"),
            )
            if outcome
            else None
        ),
    )


class SessionAuditService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def append(
        self,
        user_id: int,
        session_id: str,
        request: AppendEntriesRequest,
        *,
        from_server: bool,
    ) -> AppendEntriesResponse:
        rows = [
            repo.EntryRow(
                seq=e.seq,
                entry_id=e.entry_id,
                parent_id=e.parent_id,
                kind=e.kind,
                custom_type=e.custom_type,
                entry_ts=e.entry_ts,
                payload=e.entry,
            )
            for e in request.entries
        ]
        result = await repo.append_entries(
            self._db,
            user_id,
            session_id,
            rows,
            origin="server" if from_server else "client",
        )
        return AppendEntriesResponse(
            accepted=result.accepted,
            duplicates=result.duplicates,
            divergent=result.divergent,
            last_seq=await repo.get_last_seq(self._db, user_id, session_id),
        )

    async def get_summary(self, user_id: int, session_id: str) -> SessionSummary:
        stats = await repo.get_stats(self._db, user_id, session_id)
        if stats is None:
            raise SessionNotFoundError(session_id)
        outcomes = await repo.get_last_outcomes(self._db, user_id, [session_id])
        return _summary(stats, outcomes.get(session_id))

    async def list_entries(
        self, user_id: int, session_id: str, after_seq: int, limit: int
    ) -> list[SessionEntryOut]:
        rows = await repo.list_entries(self._db, user_id, session_id, after_seq, limit)
        if not rows and await repo.get_stats(self._db, user_id, session_id) is None:
            raise SessionNotFoundError(session_id)
        return [
            SessionEntryOut(
                seq=r.seq,
                kind=r.kind,
                custom_type=r.custom_type,
                entry_ts=r.entry_ts,
                origin=r.origin,
                entry=r.payload,
            )
            for r in rows
        ]

    async def list_sessions(self, user_id: int, limit: int) -> list[SessionSummary]:
        stats = await repo.list_stats(self._db, user_id, limit)
        outcomes = await repo.get_last_outcomes(
            self._db, user_id, [s.session_id for s in stats]
        )
        return [_summary(s, outcomes.get(s.session_id)) for s in stats]
