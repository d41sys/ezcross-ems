"""Integration tests for the append-only harness session audit copy."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.agent import AgentSessionEntry
from app.models.user import User
from app.schemas.agent import MAX_AUDIT_BATCH, MAX_AUDIT_ENTRY_BYTES
from tests.conftest import TestSession

SESSION = "user-42"
SECRET = "test-ezc-server-secret-value-32chars"
T0 = datetime(2026, 10, 28, 9, 0, 0, tzinfo=UTC)


def _entry(seq: int, **overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type": "message",
        "id": f"{SESSION}:{seq}",
        "parentId": f"{SESSION}:{seq - 1}" if seq > 1 else None,
        "timestamp": (T0 + timedelta(seconds=seq)).isoformat().replace("+00:00", "Z"),
        "message": {"role": "user", "content": f"hello {seq}"},
    }
    entry.update(overrides)
    return entry


def _body(seqs: list[int], **entry_overrides: Any) -> dict[str, Any]:
    return {
        "entries": [{"seq": s, "entry": _entry(s, **entry_overrides)} for s in seqs],
    }


def _url(session_id: str = SESSION, suffix: str = "/entries") -> str:
    return f"/api/v1/agent/sessions/{session_id}{suffix}"


@pytest.fixture
async def other_client() -> AsyncGenerator[AsyncClient, None]:
    """A second registered user, sharing the app (and DB override) of auth_client."""

    async def override_get_db() -> AsyncGenerator:  # type: ignore[return]
        async with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        email = f"other-{uuid.uuid4().hex[:8]}@example.com"
        resp = await c.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "testpassword123", "name": "Other"},
        )
        assert resp.status_code == 201, resp.text
        c.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
        yield c


async def _count(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count(AgentSessionEntry.id))) or 0)


@pytest.mark.asyncio
async def test_append_is_idempotent(auth_client: AsyncClient, db: AsyncSession) -> None:
    first = await auth_client.post(_url(), json=_body([1, 2, 3]))
    assert first.status_code == 200
    assert first.json() == {
        "accepted": 3,
        "duplicates": 0,
        "divergent": [],
        "last_seq": 3,
    }

    again = await auth_client.post(_url(), json=_body([1, 2, 3]))
    assert again.json() == {
        "accepted": 0,
        "duplicates": 3,
        "divergent": [],
        "last_seq": 3,
    }
    assert await _count(db) == 3

    overlap = await auth_client.post(_url(), json=_body([3, 4]))
    assert overlap.json()["accepted"] == 1
    assert overlap.json()["duplicates"] == 1
    assert overlap.json()["last_seq"] == 4


@pytest.mark.asyncio
async def test_divergent_seq_is_reported_and_never_overwritten(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    await auth_client.post(_url(), json=_body([1, 2]))

    other_id = _body([2], id="user-42-restarted:2")
    resp = await auth_client.post(_url(), json=other_id)
    assert resp.status_code == 200
    assert resp.json()["divergent"] == [2]
    assert resp.json()["duplicates"] == 0

    other_ts = _body([1], timestamp="2030-01-01T00:00:00Z")
    assert (await auth_client.post(_url(), json=other_ts)).json()["divergent"] == [1]

    stored = (
        await db.scalars(select(AgentSessionEntry).order_by(AgentSessionEntry.seq))
    ).all()
    assert [e.entry_id for e in stored] == [f"{SESSION}:1", f"{SESSION}:2"]


@pytest.mark.asyncio
async def test_gap_seqs_are_kept_and_last_seq_is_the_max(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(_url(), json=_body([1, 2, 5]))
    assert resp.json()["last_seq"] == 5
    summary = await auth_client.get(_url(suffix=""))
    assert summary.json()["last_seq"] == 5
    assert summary.json()["entry_count"] == 3


@pytest.mark.asyncio
async def test_entries_are_ordered_by_seq_and_paged(auth_client: AsyncClient) -> None:
    await auth_client.post(_url(), json=_body([3, 1, 2]))
    await auth_client.post(_url(), json=_body([5, 4]))

    listed = await auth_client.get(_url())
    assert [e["seq"] for e in listed.json()] == [1, 2, 3, 4, 5]
    assert listed.json()[0]["entry"]["message"]["content"] == "hello 1"
    assert listed.json()[0]["kind"] == "message"

    page = await auth_client.get(_url(), params={"after_seq": 2, "limit": 2})
    assert [e["seq"] for e in page.json()] == [3, 4]

    past_end = await auth_client.get(_url(), params={"after_seq": 99})
    assert past_end.status_code == 200
    assert past_end.json() == []


@pytest.mark.asyncio
async def test_summary_and_session_list_report_last_outcome(
    auth_client: AsyncClient,
) -> None:
    assert (await auth_client.get(_url(suffix=""))).status_code == 404

    outcome = {
        "seq": 2,
        "entry": _entry(
            2,
            type="custom",
            customType="session_outcome",
            data={"reason": "stop", "modelId": "m"},
        ),
    }
    body = _body([1])
    body["entries"].append(outcome)
    await auth_client.post(_url(), json=body)

    summary = (await auth_client.get(_url(suffix=""))).json()
    assert summary["session_id"] == SESSION
    assert summary["entry_count"] == 2
    assert summary["last_outcome"]["seq"] == 2
    assert summary["last_outcome"]["data"] == {"reason": "stop", "modelId": "m"}

    await auth_client.post(_url("user-43"), json=_body([1]))
    sessions = (await auth_client.get("/api/v1/agent/sessions")).json()
    assert {s["session_id"] for s in sessions} == {SESSION, "user-43"}
    by_id = {s["session_id"]: s for s in sessions}
    assert by_id["user-43"]["last_outcome"] is None
    assert by_id[SESSION]["last_outcome"]["seq"] == 2


@pytest.mark.asyncio
async def test_session_start_is_the_first_entry_timestamp(
    auth_client: AsyncClient,
) -> None:
    resp = await auth_client.post(_url(), json=_body([2, 1, 3]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["accepted"] == 3

    summary = (await auth_client.get(_url(suffix=""))).json()
    assert datetime.fromisoformat(summary["started_at"]) == T0 + timedelta(seconds=1)


@pytest.mark.asyncio
async def test_other_users_cannot_read_or_extend_a_session(
    auth_client: AsyncClient, other_client: AsyncClient, db: AsyncSession
) -> None:
    await auth_client.post(_url(), json=_body([1, 2]))

    assert (await other_client.get(_url(suffix=""))).status_code == 404
    assert (await other_client.get(_url())).status_code == 404
    assert (await other_client.get("/api/v1/agent/sessions")).json() == []

    # Same session id and seq from another user is an independent session, not a clash.
    theirs = await other_client.post(_url(), json=_body([1], id="theirs:1"))
    assert theirs.json() == {
        "accepted": 1,
        "duplicates": 0,
        "divergent": [],
        "last_seq": 1,
    }
    mine = (await auth_client.get(_url())).json()
    assert [e["entry"]["id"] for e in mine] == [f"{SESSION}:1", f"{SESSION}:2"]
    assert await _count(db) == 3


@pytest.mark.asyncio
async def test_requires_authentication(client: AsyncClient) -> None:
    assert (await client.post(_url(), json=_body([1]))).status_code in (401, 403)
    assert (await client.get(_url(suffix=""))).status_code in (401, 403)


@pytest.mark.asyncio
async def test_batch_and_entry_size_limits_are_422(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    ok = await auth_client.post(_url(), json=_body(list(range(1, MAX_AUDIT_BATCH + 1))))
    assert ok.status_code == 200
    assert ok.json()["accepted"] == MAX_AUDIT_BATCH

    too_many = await auth_client.post(
        _url(), json=_body(list(range(1, MAX_AUDIT_BATCH + 2)))
    )
    assert too_many.status_code == 422

    big = _body([200], message={"role": "user", "content": "x" * MAX_AUDIT_ENTRY_BYTES})
    assert (await auth_client.post(_url(), json=big)).status_code == 422

    near = _body(
        [201],
        message={"role": "user", "content": "x" * (MAX_AUDIT_ENTRY_BYTES - 1024)},
    )
    assert (await auth_client.post(_url(), json=near)).status_code == 200

    assert await _count(db) == MAX_AUDIT_BATCH + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b["entries"][0].update(seq=0),
        lambda b: b["entries"].append(dict(b["entries"][0])),
        lambda b: b["entries"].clear(),
        lambda b: b["entries"][0]["entry"].update(type="bogus"),
        lambda b: b["entries"][0]["entry"].update(timestamp="yesterday"),
        lambda b: b["entries"][0]["entry"].pop("id"),
        lambda b: b["entries"][0]["entry"].update(type="custom"),
    ],
    ids=[
        "seq0",
        "duplicate-seq",
        "empty",
        "bad-kind",
        "bad-timestamp",
        "no-id",
        "custom-without-type",
    ],
)
async def test_malformed_entries_are_422(auth_client: AsyncClient, mutate: Any) -> None:
    body = _body([1])
    mutate(body)
    assert (await auth_client.post(_url(), json=body)).status_code == 422


@pytest.mark.asyncio
async def test_oversize_session_id_is_422(auth_client: AsyncClient) -> None:
    resp = await auth_client.post(_url("s" * 129), json=_body([1]))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_origin_is_server_only_with_the_shared_secret(
    auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EZC_SERVER_SECRET", SECRET)

    await auth_client.post(_url(), json=_body([1]))
    await auth_client.post(
        _url(), json=_body([2]), headers={"X-EZC-Server-Secret": "wrong"}
    )
    await auth_client.post(
        _url(), json=_body([3]), headers={"X-EZC-Server-Secret": SECRET}
    )

    origins = [e["origin"] for e in (await auth_client.get(_url())).json()]
    assert origins == ["client", "client", "server"]


@pytest.mark.asyncio
async def test_empty_server_secret_never_grants_server_origin(
    auth_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EZC_SERVER_SECRET", "")
    await auth_client.post(_url(), json=_body([1]), headers={"X-EZC-Server-Secret": ""})
    assert (await auth_client.get(_url())).json()[0]["origin"] == "client"


@pytest.mark.asyncio
async def test_entries_cannot_be_updated_or_deleted(auth_client: AsyncClient) -> None:
    await auth_client.post(_url(), json=_body([1]))
    for method in ("put", "patch", "delete"):
        for suffix in ("", "/entries"):
            resp = await auth_client.request(method, _url(suffix=suffix), json={})
            assert resp.status_code == 405
    assert len((await auth_client.get(_url())).json()) == 1


@pytest.mark.asyncio
async def test_rows_are_deleted_with_their_user(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    await auth_client.post(_url(), json=_body([1, 2]))
    user = (await db.scalars(select(User))).first()
    assert user is not None
    await db.delete(user)
    await db.flush()
    assert await _count(db) == 0
