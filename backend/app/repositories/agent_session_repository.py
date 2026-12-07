"""Append-only repository for the harness session audit copy.

Exposes insert and select only. Every query filters on ``user_id`` so another
user's session is indistinguishable from a missing one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.models.agent import AgentSessionEntry

OUTCOME_CUSTOM_TYPE = "session_outcome"
MAX_INSERT_BATCH_SIZE = 500
MAX_ENTRIES_LIMIT = 1000
MAX_SESSIONS_LIMIT = 200
MAX_OUTCOME_SESSION_IDS = 500


def _clamp_limit(limit: int, *, maximum: int) -> int:
    """Clamp a query limit to ``[0, maximum]``."""
    return max(0, min(limit, maximum))


@dataclass(frozen=True)
class EntryRow:
    seq: int
    entry_id: str
    parent_id: str | None
    kind: str
    custom_type: str | None
    entry_ts: datetime
    payload: dict[str, Any]


@dataclass(frozen=True)
class AppendResult:
    accepted: int
    duplicates: int
    divergent: list[int]


@dataclass(frozen=True)
class SessionStats:
    session_id: str
    started_at: datetime
    entry_count: int
    last_seq: int
    last_entry_at: datetime


async def append_entries(
    db: AsyncSession,
    user_id: int,
    session_id: str,
    rows: Sequence[EntryRow],
    origin: str,
) -> AppendResult:
    """Insert rows; a seq already stored is skipped (never overwritten).

    A skipped seq whose stored ``entry_id``/``entry_ts`` differ from the
    incoming row is reported as divergent.
    """
    if not rows:
        return AppendResult(accepted=0, duplicates=0, divergent=[])

    ordered = sorted(rows, key=lambda r: r.seq)
    inserted: set[int] = set()
    for start in range(0, len(ordered), MAX_INSERT_BATCH_SIZE):
        batch = ordered[start : start + MAX_INSERT_BATCH_SIZE]
        stmt = (
            pg_insert(AgentSessionEntry)
            .values(
                [
                    {
                        "user_id": user_id,
                        "session_id": session_id,
                        "seq": r.seq,
                        "entry_id": r.entry_id,
                        "parent_id": r.parent_id,
                        "kind": r.kind,
                        "custom_type": r.custom_type,
                        "entry_ts": r.entry_ts,
                        "payload": r.payload,
                        "origin": origin,
                    }
                    for r in batch
                ]
            )
            .on_conflict_do_nothing(index_elements=["user_id", "session_id", "seq"])
            .returning(AgentSessionEntry.seq)
        )
        inserted.update((await db.execute(stmt)).scalars().all())

    skipped = [r for r in ordered if r.seq not in inserted]
    divergent: list[int] = []
    if skipped:
        skipped_seqs = list(dict.fromkeys(r.seq for r in skipped))
        stored: dict[int, tuple[str, datetime]] = {}
        for start in range(0, len(skipped_seqs), MAX_INSERT_BATCH_SIZE):
            seq_batch = skipped_seqs[start : start + MAX_INSERT_BATCH_SIZE]
            rows_result = (
                await db.execute(
                    select(
                        AgentSessionEntry.seq,
                        AgentSessionEntry.entry_id,
                        AgentSessionEntry.entry_ts,
                    ).where(
                        AgentSessionEntry.user_id == user_id,
                        AgentSessionEntry.session_id == session_id,
                        AgentSessionEntry.seq.in_(seq_batch),
                    )
                )
            ).all()
            for seq, entry_id, entry_ts in rows_result:
                stored[seq] = (entry_id, entry_ts)
        divergent = [
            r.seq for r in skipped if stored.get(r.seq) != (r.entry_id, r.entry_ts)
        ]
    return AppendResult(
        accepted=len(inserted),
        duplicates=len(skipped) - len(divergent),
        divergent=divergent,
    )


async def get_last_seq(db: AsyncSession, user_id: int, session_id: str) -> int:
    value = await db.scalar(
        select(func.max(AgentSessionEntry.seq)).where(
            AgentSessionEntry.user_id == user_id,
            AgentSessionEntry.session_id == session_id,
        )
    )
    return int(value or 0)


async def list_entries(
    db: AsyncSession,
    user_id: int,
    session_id: str,
    after_seq: int,
    limit: int,
) -> list[AgentSessionEntry]:
    safe_after_seq = max(0, after_seq)
    safe_limit = _clamp_limit(limit, maximum=MAX_ENTRIES_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        select(AgentSessionEntry)
        .where(
            AgentSessionEntry.user_id == user_id,
            AgentSessionEntry.session_id == session_id,
            AgentSessionEntry.seq > safe_after_seq,
        )
        .order_by(AgentSessionEntry.seq)
        .limit(safe_limit)
    )
    return list(result.scalars().all())


def _stats_query() -> Select[str, datetime, int, int, datetime]:
    return select(
        AgentSessionEntry.session_id,
        func.min(AgentSessionEntry.entry_ts),
        func.count(AgentSessionEntry.id),
        func.max(AgentSessionEntry.seq),
        func.max(AgentSessionEntry.entry_ts),
    ).group_by(AgentSessionEntry.session_id)


def _stats(row: Row[str, datetime, int, int, datetime]) -> SessionStats:
    return SessionStats(
        session_id=row[0],
        started_at=row[1],
        entry_count=int(row[2]),
        last_seq=int(row[3]),
        last_entry_at=row[4],
    )


async def get_stats(
    db: AsyncSession, user_id: int, session_id: str
) -> SessionStats | None:
    result = await db.execute(
        _stats_query().where(
            AgentSessionEntry.user_id == user_id,
            AgentSessionEntry.session_id == session_id,
        )
    )
    row = result.first()
    return _stats(row) if row is not None else None


async def list_stats(db: AsyncSession, user_id: int, limit: int) -> list[SessionStats]:
    safe_limit = _clamp_limit(limit, maximum=MAX_SESSIONS_LIMIT)
    if safe_limit == 0:
        return []
    result = await db.execute(
        _stats_query()
        .where(AgentSessionEntry.user_id == user_id)
        .order_by(
            func.max(AgentSessionEntry.entry_ts).desc(),
            AgentSessionEntry.session_id.asc(),
        )
        .limit(safe_limit)
    )
    return [_stats(row) for row in result.all()]


async def get_last_outcomes(
    db: AsyncSession, user_id: int, session_ids: Sequence[str]
) -> dict[str, AgentSessionEntry]:
    """Latest ``session_outcome`` entry per session id."""
    unique_ids = list(dict.fromkeys(session_ids))
    if not unique_ids:
        return {}
    outcomes: dict[str, AgentSessionEntry] = {}
    for start in range(0, len(unique_ids), MAX_OUTCOME_SESSION_IDS):
        id_batch = unique_ids[start : start + MAX_OUTCOME_SESSION_IDS]
        result = await db.execute(
            select(AgentSessionEntry)
            .ext(distinct_on(AgentSessionEntry.session_id))
            .where(
                AgentSessionEntry.user_id == user_id,
                AgentSessionEntry.session_id.in_(id_batch),
                AgentSessionEntry.kind == "custom",
                AgentSessionEntry.custom_type == OUTCOME_CUSTOM_TYPE,
            )
            .order_by(AgentSessionEntry.session_id, AgentSessionEntry.seq.desc())
        )
        for entry in result.scalars().all():
            outcomes[entry.session_id] = entry
    return outcomes
