"""Live PostgreSQL integration tests for LEC, Strategy, and Tasks hardening."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, event, update

from app.api.v1.endpoints.jobs import get_job_service
from app.main import app
from app.models.environment import Environment
from app.models.workspace import WorkspaceMember
from app.repositories.lec import get_building_ids_by_lec_ids
from app.schemas.job import JobKind
from app.services.job_service import JobService
from app.services.job_store import InMemoryJobStore
from tests.conftest import TestSession, test_engine


async def _register(
    client: AsyncClient,
    email: str,
    name: str = "Hardening User",
) -> tuple[int, dict[str, str], int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "name": name},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    ws_resp = await client.get("/api/v1/workspaces", headers=headers)
    assert ws_resp.status_code == 200, ws_resp.text
    ws_id = int(ws_resp.json()[0]["id"])
    return int(body["id"]), headers, ws_id


async def _create_env(
    client: AsyncClient,
    headers: dict[str, str],
    *,
    name: str = "Hardening Env",
) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={"name": name, "environment_type": "LEC", "country": "NL"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _create_lec(
    client: AsyncClient,
    headers: dict[str, str],
    env_id: int,
    name: str,
) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/lecs",
        json={"name": name, "transformer_capacity_kw": 350.0},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _create_building(
    client: AsyncClient,
    headers: dict[str, str],
    env_id: int,
    name: str,
) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/buildings",
        json={
            "name": name,
            "building_type": "RESIDENTIAL",
            "floor_area_m2": 180.0,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


async def _create_scenario(
    client: AsyncClient,
    headers: dict[str, str],
    env_id: int,
    name: str = "Baseline Scenario",
) -> int:
    resp = await client.post(
        f"/api/v1/environments/{env_id}/scenarios",
        json={"name": name, "strategy": "SELF_CONSUMPTION"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


@contextmanager
def _count_sql_statements() -> Iterator[list[str]]:
    statements: list[str] = []

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(
        test_engine.sync_engine, "before_cursor_execute", _before_cursor_execute
    )
    try:
        yield statements
    finally:
        event.remove(
            test_engine.sync_engine, "before_cursor_execute", _before_cursor_execute
        )


# ── Tasks Endpoint Security & Validation ───────────────────────────────────────


@pytest.mark.asyncio
async def test_tasks_status_rejects_untracked_and_malformed_ids(
    client: AsyncClient,
) -> None:
    user_a_id, headers_a, _ = await _register(client, "tasks-owner@example.com")
    _, headers_b, _ = await _register(client, "tasks-other@example.com")

    store = InMemoryJobStore()
    service = JobService(
        store=store,
        dispatcher=lambda _job: "celery-owned-task-1",
        revoker=lambda _tid: None,
        inspector=lambda _tid: None,
    )
    app.dependency_overrides[get_job_service] = lambda: service

    # Unauthenticated request denied
    unauth = await client.get("/api/v1/tasks/untracked-uuid-123/status")
    assert unauth.status_code == 401

    # Untracked task ID returns 404 (Celery AsyncResult fallback closed)
    untracked = await client.get(
        "/api/v1/tasks/untracked-uuid-123/status",
        headers=headers_a,
    )
    assert untracked.status_code == 404

    # Control characters, blank, and >128 char IDs return 422
    for invalid_path in (
        "/api/v1/tasks/%00bad/status",
        "/api/v1/tasks/%0abad/status",
        "/api/v1/tasks/%7fbad/status",
        "/api/v1/tasks/%20%20%20/status",
        f"/api/v1/tasks/{'x' * 129}/status",
    ):
        resp = await client.get(invalid_path, headers=headers_a)
        assert resp.status_code == 422, (
            f"{invalid_path} -> {resp.status_code}: {resp.text}"
        )

    # Tracked job is visible to owner without X-Workspace-ID, hidden from other user
    job = await service.start_job(user_id=user_a_id, kind=JobKind.SIMULATION)
    assert job.celery_task_id == "celery-owned-task-1"

    owner_resp = await client.get(
        "/api/v1/tasks/celery-owned-task-1/status",
        headers=headers_a,
    )
    assert owner_resp.status_code == 200, owner_resp.text
    assert owner_resp.json()["job_id"] == job.job_id
    assert owner_resp.json()["state"] == "PENDING"

    other_resp = await client.get(
        "/api/v1/tasks/celery-owned-task-1/status",
        headers=headers_b,
    )
    assert other_resp.status_code == 404


# ── Strategy Scope Validation & Non-Positive ID Guards ─────────────────────────


@pytest.mark.asyncio
async def test_strategies_scope_mismatch_returns_422_and_non_positive_ids_404(
    client: AsyncClient,
) -> None:
    _, headers, _ = await _register(client, "strat-hardening@example.com")
    env_id = await _create_env(client, headers)
    other_env_id = await _create_env(client, headers, name="Other Env")
    lec_id = await _create_lec(client, headers, env_id, "LEC Main")
    building_id = await _create_building(client, headers, env_id, "Bldg Main")
    other_building_id = await _create_building(
        client, headers, other_env_id, "Foreign Bldg"
    )
    other_lec_id = await _create_lec(client, headers, other_env_id, "Foreign LEC")
    scenario_id = await _create_scenario(client, headers, env_id)

    invalid_payloads: list[dict[str, Any]] = [
        {
            "name": "Building with LEC",
            "scope": "BUILDING",
            "building_id": building_id,
            "lec_id": lec_id,
            "algorithm": "RULE_BASED",
        },
        {
            "name": "Building missing ID",
            "scope": "BUILDING",
            "algorithm": "RULE_BASED",
        },
        {
            "name": "LEC with Building",
            "scope": "LEC",
            "building_id": building_id,
            "lec_id": lec_id,
            "algorithm": "RULE_BASED",
        },
        {
            "name": "LEC missing ID",
            "scope": "LEC",
            "algorithm": "RULE_BASED",
        },
        {
            "name": "Network with Building",
            "scope": "NETWORK",
            "building_id": building_id,
            "algorithm": "RULE_BASED",
        },
        {
            "name": "Network with LEC",
            "scope": "NETWORK",
            "lec_id": lec_id,
            "algorithm": "RULE_BASED",
        },
    ]
    for payload in invalid_payloads:
        resp = await client.post(
            f"/api/v1/scenarios/{scenario_id}/strategies",
            json=payload,
            headers=headers,
        )
        assert resp.status_code == 422, f"{payload} -> {resp.status_code}: {resp.text}"

    # Cross-environment target FKs return 404
    cross_bldg = await client.post(
        f"/api/v1/scenarios/{scenario_id}/strategies",
        json={
            "name": "Cross Env Bldg",
            "scope": "BUILDING",
            "building_id": other_building_id,
            "algorithm": "RULE_BASED",
        },
        headers=headers,
    )
    assert cross_bldg.status_code == 404

    cross_lec = await client.post(
        f"/api/v1/scenarios/{scenario_id}/strategies",
        json={
            "name": "Cross Env LEC",
            "scope": "LEC",
            "lec_id": other_lec_id,
            "algorithm": "RULE_BASED",
        },
        headers=headers,
    )
    assert cross_lec.status_code == 404

    # Non-positive scenario/strategy IDs cleanly return 404 (never 500)
    for bad_id in (0, -1):
        assert (
            await client.post(
                f"/api/v1/scenarios/{bad_id}/strategies",
                json={
                    "name": "Network Strategy",
                    "scope": "NETWORK",
                    "algorithm": "RULE_BASED",
                },
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/v1/scenarios/{bad_id}/strategies",
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.delete(
                f"/api/v1/strategies/{bad_id}",
                headers=headers,
            )
        ).status_code == 404

    # Valid BUILDING, LEC, and NETWORK strategies succeed and can be listed & deleted
    created_ids: list[int] = []
    for valid_payload in (
        {
            "name": "Building Strat",
            "scope": "BUILDING",
            "building_id": building_id,
            "algorithm": "RULE_BASED",
        },
        {
            "name": "LEC Strat",
            "scope": "LEC",
            "lec_id": lec_id,
            "algorithm": "RULE_BASED",
        },
        {
            "name": "Network Strat",
            "scope": "NETWORK",
            "algorithm": "RULE_BASED",
        },
    ):
        resp = await client.post(
            f"/api/v1/scenarios/{scenario_id}/strategies",
            json=valid_payload,
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        created_ids.append(int(resp.json()["id"]))

    listed = await client.get(
        f"/api/v1/scenarios/{scenario_id}/strategies",
        headers=headers,
    )
    assert listed.status_code == 200
    assert [int(item["id"]) for item in listed.json()] == created_ids

    del_resp = await client.delete(
        f"/api/v1/strategies/{created_ids[0]}",
        headers=headers,
    )
    assert del_resp.status_code == 204


# ── LEC N+1 Elimination Query-Count Regression ─────────────────────────────────


@pytest.mark.asyncio
async def test_list_lecs_eliminates_n_plus_one_queries(client: AsyncClient) -> None:
    _, headers, _ = await _register(client, "lec-batch@example.com")
    env_id = await _create_env(client, headers)

    # Create 1 LEC with 2 assigned buildings and measure SQL statement count
    lec_1 = await _create_lec(client, headers, env_id, "LEC 01")
    b1 = await _create_building(client, headers, env_id, "B 01")
    b2 = await _create_building(client, headers, env_id, "B 02")
    for bid in (b1, b2):
        assign = await client.post(
            f"/api/v1/lecs/{lec_1}/buildings",
            json={"building_id": bid},
            headers=headers,
        )
        assert assign.status_code == 200, assign.text

    with _count_sql_statements() as queries_1:
        resp_1 = await client.get(
            f"/api/v1/environments/{env_id}/lecs",
            headers=headers,
        )
    assert resp_1.status_code == 200, resp_1.text
    assert resp_1.headers["X-Total-Count"] == "1"
    assert resp_1.json()[0]["building_ids"] == sorted([b1, b2])

    # Add 9 more LECs (total 10), assigning a building to every odd LEC
    expected_map: dict[int, list[int]] = {lec_1: sorted([b1, b2])}
    for idx in range(2, 11):
        lid = await _create_lec(client, headers, env_id, f"LEC {idx:02d}")
        if idx % 2 == 1:
            bid = await _create_building(client, headers, env_id, f"B {idx:02d}")
            assign = await client.post(
                f"/api/v1/lecs/{lid}/buildings",
                json={"building_id": bid},
                headers=headers,
            )
            assert assign.status_code == 200, assign.text
            expected_map[lid] = [bid]
        else:
            expected_map[lid] = []

    with _count_sql_statements() as queries_10:
        resp_10 = await client.get(
            f"/api/v1/environments/{env_id}/lecs",
            headers=headers,
        )
    assert resp_10.status_code == 200, resp_10.text
    assert resp_10.headers["X-Total-Count"] == "10"
    returned_map = {int(item["id"]): item["building_ids"] for item in resp_10.json()}
    assert returned_map == expected_map

    # O(1) SQL queries: 10 LECs executes the exact same number of SQL statements as 1 LEC
    assert len(queries_10) == len(queries_1), (
        f"Expected O(1) SQL count; got {len(queries_1)} for 1 LEC vs "
        f"{len(queries_10)} for 10 LECs"
    )

    # Also verify batched repository helper directly (dedup, non-positive filtering, empty)
    async with TestSession() as db:
        assert await get_building_ids_by_lec_ids(db, [], environment_id=env_id) == {}
        assert (
            await get_building_ids_by_lec_ids(db, [0, -3], environment_id=env_id) == {}
        )
        direct = await get_building_ids_by_lec_ids(
            db, [lec_1, lec_1, -1], environment_id=env_id
        )
        assert direct == {lec_1: sorted([b1, b2])}

    # Non-positive LEC/env IDs return 404 cleanly
    assert (
        await client.get("/api/v1/environments/0/lecs", headers=headers)
    ).status_code == 404
    assert (await client.get("/api/v1/lecs/-1", headers=headers)).status_code == 404


# ── Workspace Revocation Authorization Enforcement ─────────────────────────────


@pytest.mark.asyncio
async def test_workspace_membership_revocation_blocks_lec_and_strategy_access(
    client: AsyncClient,
) -> None:
    user_id, headers, workspace_id = await _register(client, "ws-revoke@example.com")
    env_id = await _create_env(client, headers)

    # Bind the environment to the user's workspace in PostgreSQL
    async with TestSession() as db:
        await db.execute(
            update(Environment)
            .where(Environment.id == env_id)
            .values(workspace_id=workspace_id)
        )
        await db.commit()

    lec_id = await _create_lec(client, headers, env_id, "Workspace LEC")
    building_id = await _create_building(client, headers, env_id, "Workspace Bldg")
    scenario_id = await _create_scenario(client, headers, env_id)

    strat_resp = await client.post(
        f"/api/v1/scenarios/{scenario_id}/strategies",
        json={
            "name": "Workspace Strategy",
            "scope": "NETWORK",
            "algorithm": "RULE_BASED",
        },
        headers=headers,
    )
    assert strat_resp.status_code == 201, strat_resp.text
    strategy_id = int(strat_resp.json()["id"])

    # Sanity check: accessible while user is a workspace member
    assert (
        await client.get(f"/api/v1/environments/{env_id}/lecs", headers=headers)
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/scenarios/{scenario_id}/strategies", headers=headers)
    ).status_code == 200

    # Revoke workspace membership directly in PostgreSQL
    async with TestSession() as db:
        await db.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user_id,
            )
        )
        await db.commit()

    # All LEC endpoints now return 404
    assert (
        await client.get(f"/api/v1/environments/{env_id}/lecs", headers=headers)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/environments/{env_id}/lecs",
            json={"name": "Blocked LEC", "transformer_capacity_kw": 100.0},
            headers=headers,
        )
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/lecs/{lec_id}", headers=headers)
    ).status_code == 404
    assert (
        await client.patch(
            f"/api/v1/lecs/{lec_id}",
            json={"name": "Blocked Rename"},
            headers=headers,
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/lecs/{lec_id}/buildings",
            json={"building_id": building_id},
            headers=headers,
        )
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/lecs/{lec_id}/topologies", headers=headers)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/lecs/{lec_id}/parameters", headers=headers)
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/lecs/{lec_id}", headers=headers)
    ).status_code == 404

    # All Strategy endpoints now return 404
    assert (
        await client.get(f"/api/v1/scenarios/{scenario_id}/strategies", headers=headers)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/scenarios/{scenario_id}/strategies",
            json={
                "name": "Blocked Strategy",
                "scope": "NETWORK",
                "algorithm": "RULE_BASED",
            },
            headers=headers,
        )
    ).status_code == 404
    assert (
        await client.delete(f"/api/v1/strategies/{strategy_id}", headers=headers)
    ).status_code == 404
