"""Business logic for the harness session audit copy."""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Mapping
from typing import Any, Final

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

logger = logging.getLogger(__name__)

MAX_SESSION_ID_LENGTH: Final[int] = 128
MAX_LIST_ENTRIES_LIMIT: Final[int] = 1000
MAX_LIST_SESSIONS_LIMIT: Final[int] = 200


class SessionNotFoundError(LookupError):
    """No stored entries for this user and session id."""


def _require_positive_id(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _validate_session_id(session_id: str) -> str:
    if (
        not isinstance(session_id, str)
        or not 1 <= len(session_id) <= MAX_SESSION_ID_LENGTH
        or not session_id.strip()
        or "\x00" in session_id
    ):
        raise ValueError(
            f"session_id must be a non-empty string of at most {MAX_SESSION_ID_LENGTH} chars"
        )
    return session_id


def _require_int_in_range(
    value: int, field_name: str, *, minimum: int, maximum: int | None = None
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer")
    if value < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field_name} must be <= {maximum}")
    return value


def _assert_finite_payload(value: Any, path: str = "entry") -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite numeric value at {path}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _assert_finite_payload(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _assert_finite_payload(item, f"{path}[{idx}]")


def _summary(
    stats: repo.SessionStats, outcome: AgentSessionEntry | None
) -> SessionSummary:
    outcome_out: SessionOutcomeOut | None = None
    if outcome is not None:
        outcome_data = (
            copy.deepcopy(outcome.payload.get("data"))
            if isinstance(outcome.payload, Mapping)
            else None
        )
        outcome_out = SessionOutcomeOut(
            seq=outcome.seq,
            entry_ts=outcome.entry_ts,
            data=outcome_data,
        )
    return SessionSummary(
        session_id=stats.session_id,
        started_at=stats.started_at,
        entry_count=stats.entry_count,
        last_seq=stats.last_seq,
        last_entry_at=stats.last_entry_at,
        last_outcome=outcome_out,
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
        _require_positive_id(user_id, "user_id")
        _validate_session_id(session_id)
        if not isinstance(request, AppendEntriesRequest):
            raise TypeError("request must be an AppendEntriesRequest instance")
        if not isinstance(from_server, bool):
            raise TypeError("from_server must be a boolean")
        if not request.entries:
            raise ValueError("entries must not be empty")

        rows: list[repo.EntryRow] = []
        for idx, e in enumerate(request.entries):
            _assert_finite_payload(e.entry, f"entries[{idx}].entry")
            rows.append(
                repo.EntryRow(
                    seq=e.seq,
                    entry_id=e.entry_id,
                    parent_id=e.parent_id,
                    kind=e.kind,
                    custom_type=e.custom_type,
                    entry_ts=e.entry_ts,
                    payload=copy.deepcopy(e.entry),
                )
            )
        result = await repo.append_entries(
            self._db,
            user_id,
            session_id,
            rows,
            origin="server" if from_server else "client",
        )
        divergent = list(result.divergent)
        if divergent:
            logger.warning(
                "Divergent session audit entries detected for user_id=%d session_id=%s seqs=%s",
                user_id,
                session_id,
                divergent,
            )
        return AppendEntriesResponse(
            accepted=result.accepted,
            duplicates=result.duplicates,
            divergent=divergent,
            last_seq=await repo.get_last_seq(self._db, user_id, session_id),
        )

    async def get_summary(self, user_id: int, session_id: str) -> SessionSummary:
        _require_positive_id(user_id, "user_id")
        _validate_session_id(session_id)
        stats = await repo.get_stats(self._db, user_id, session_id)
        if stats is None:
            raise SessionNotFoundError(session_id)
        outcomes = await repo.get_last_outcomes(self._db, user_id, [session_id])
        return _summary(stats, outcomes.get(session_id))

    async def list_entries(
        self, user_id: int, session_id: str, after_seq: int, limit: int
    ) -> list[SessionEntryOut]:
        _require_positive_id(user_id, "user_id")
        _validate_session_id(session_id)
        _require_int_in_range(after_seq, "after_seq", minimum=0)
        _require_int_in_range(limit, "limit", minimum=1, maximum=MAX_LIST_ENTRIES_LIMIT)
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
                entry=(
                    copy.deepcopy(dict(r.payload))
                    if isinstance(r.payload, Mapping)
                    else {}
                ),
            )
            for r in rows
        ]

    async def list_sessions(self, user_id: int, limit: int) -> list[SessionSummary]:
        _require_positive_id(user_id, "user_id")
        _require_int_in_range(
            limit, "limit", minimum=1, maximum=MAX_LIST_SESSIONS_LIMIT
        )
        stats = await repo.list_stats(self._db, user_id, limit)
        if not stats:
            return []
        outcomes = await repo.get_last_outcomes(
            self._db, user_id, [s.session_id for s in stats]
        )
        return [_summary(s, outcomes.get(s.session_id)) for s in stats]
