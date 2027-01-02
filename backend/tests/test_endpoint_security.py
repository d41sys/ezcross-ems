"""Security regression tests for Issue #108.

Verifies:
1. Optimization endpoints require authentication (401/403 when unauthenticated, 200 when authenticated):
   - POST /api/v1/confidence-intervals
   - GET  /api/v1/confidence-intervals/supported-algorithms
   - POST /api/v1/algorithm-ranking
   - GET  /api/v1/algorithm-ranking/presets
   - POST /api/v1/pareto-frontier
2. /api/v1/config enforces strict scope validation, role checks, and tenant isolation in ConfigService:
   - global      : any authenticated user reads (200); only Role.ADMIN writes (403 for non-admin, 200 for ADMIN)
   - workspace   : members read (200); non-members blocked (403); VIEWER/MEMBER blocked from write (403);
                   ADMIN/OWNER can write (200); nonexistent workspace returns 404
   - environment : owner reads & writes (200); foreign user or nonexistent environment returns 404
   - invalid scope / invalid scope_id returns 422
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import Role, WorkspaceRole
from app.models.user import User
from app.repositories import workspace_repository

_VALID_CI_PAYLOAD: dict[str, Any] = {
    "inputs": {
        "environment_id": 1,
        "horizon_hours": 24,
        "pv_forecast_p50": [0.0] * 24,
        "demand_forecast": [10.0] * 24,
        "assets": [],
        "tariffs": {
            "import_prices": [0.25] * 24,
            "export_prices": [0.10] * 24,
        },
    },
    "algorithm_name": "sac",
    "n_runs": 1,
    "seeds": [42],
}

_VALID_RANKING_PAYLOAD: dict[str, Any] = {
    "algorithm_results": [
        {
            "algorithm": "MILP",
            "cost_eur": 42.0,
            "solve_time_s": 5.2,
            "violations": 0,
        },
        {
            "algorithm": "SAC",
            "cost_eur": 45.5,
            "solve_time_s": 0.1,
            "violations": 2,
        },
    ],
    "cost_weight": 0.25,
    "speed_weight": 0.25,
    "reliability_weight": 0.25,
    "explainability_weight": 0.25,
}

_VALID_PARETO_PAYLOAD: dict[str, Any] = {
    "algorithm_results": [
        {
            "algorithm": "MILP",
            "objectives": {"cost_eur": 42.0, "solve_time_s": 5.2},
        },
        {
            "algorithm": "SAC",
            "objectives": {"cost_eur": 45.5, "solve_time_s": 0.1},
        },
    ],
}


async def _register(
    client: AsyncClient, email: str, name: str = "Security Test User"
) -> tuple[int, dict[str, str]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "testpassword123", "name": name},
    )
    assert resp.status_code == 201, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return int(me.json()["id"]), headers


async def _first_workspace_id(client: AsyncClient, headers: dict[str, str]) -> int:
    resp = await client.get("/api/v1/workspaces", headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()[0]["id"])


async def _create_environment(client: AsyncClient, headers: dict[str, str]) -> int:
    resp = await client.post(
        "/api/v1/environments",
        json={
            "name": "Tenant Isolated Env",
            "environment_type": "BUILDING",
            "country": "NL",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


# ---------------------------------------------------------------------------
# Optimization endpoint authentication
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_optimization_endpoints_reject_unauthenticated(
    client: AsyncClient,
) -> None:
    """All optimization analysis routes must reject unauthenticated requests."""
    ci_post = await client.post("/api/v1/confidence-intervals", json=_VALID_CI_PAYLOAD)
    assert ci_post.status_code in (401, 403)

    ci_get = await client.get("/api/v1/confidence-intervals/supported-algorithms")
    assert ci_get.status_code in (401, 403)

    ranking_post = await client.post(
        "/api/v1/algorithm-ranking", json=_VALID_RANKING_PAYLOAD
    )
    assert ranking_post.status_code in (401, 403)

    ranking_presets = await client.get("/api/v1/algorithm-ranking/presets")
    assert ranking_presets.status_code in (401, 403)

    pareto_post = await client.post(
        "/api/v1/pareto-frontier", json=_VALID_PARETO_PAYLOAD
    )
    assert pareto_post.status_code in (401, 403)


@pytest.mark.asyncio
async def test_optimization_endpoints_succeed_authenticated(
    auth_client: AsyncClient,
) -> None:
    """Authenticated callers can access optimization ranking, presets, pareto, and CI routes."""
    ci_get = await auth_client.get("/api/v1/confidence-intervals/supported-algorithms")
    assert ci_get.status_code == 200
    assert "sac" in ci_get.json()

    ranking_post = await auth_client.post(
        "/api/v1/algorithm-ranking", json=_VALID_RANKING_PAYLOAD
    )
    assert ranking_post.status_code == 200
    assert ranking_post.json()["algorithms_ranked"] == 2

    ranking_presets = await auth_client.get("/api/v1/algorithm-ranking/presets")
    assert ranking_presets.status_code == 200
    assert "balanced" in ranking_presets.json()

    pareto_post = await auth_client.post(
        "/api/v1/pareto-frontier", json=_VALID_PARETO_PAYLOAD
    )
    assert pareto_post.status_code == 200
    assert pareto_post.json()["num_total"] == 2


# ---------------------------------------------------------------------------
# Config endpoints — global scope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_config_global_scope_read_and_admin_write(
    client: AsyncClient,
    db: AsyncSession,
) -> None:
    """Global config: any authenticated user may read; only Role.ADMIN may write."""
    # Unauthenticated rejected
    assert (await client.get("/api/v1/config")).status_code in (401, 403)
    assert (
        await client.patch(
            "/api/v1/config/costs.discount_rate",
            json={"scope": "global", "value_json": 0.05},
        )
    ).status_code in (401, 403)

    user_id, user_headers = await _register(client, "config-regular@example.com")
    admin_id, admin_headers = await _register(client, "config-admin@example.com")

    result = await db.execute(select(User).where(User.id == admin_id))
    admin_user = result.scalar_one()
    admin_user.role = Role.ADMIN
    await db.commit()

    # Non-admin can read global config
    read_resp = await client.get(
        "/api/v1/config", params={"scope": "global"}, headers=user_headers
    )
    assert read_resp.status_code == 200
    assert isinstance(read_resp.json(), list)

    # Non-admin cannot write global config
    forbidden_write = await client.patch(
        "/api/v1/config/costs.discount_rate",
        json={"scope": "global", "value_json": 0.05},
        headers=user_headers,
    )
    assert forbidden_write.status_code == 403

    # Platform ADMIN can write global config
    admin_write = await client.patch(
        "/api/v1/config/costs.discount_rate",
        json={
            "scope": "global",
            "value_json": 0.05,
            "description": "Default discount rate",
        },
        headers=admin_headers,
    )
    assert admin_write.status_code == 200, admin_write.text
    assert admin_write.json()["key"] == "costs.discount_rate"
    assert admin_write.json()["value_json"] == 0.05
    assert admin_write.json()["updated_by"] == admin_id

    # Non-admin reads the updated global config
    after_read = await client.get(
        "/api/v1/config", params={"scope": "global"}, headers=user_headers
    )
    assert after_read.status_code == 200
    assert any(p["key"] == "costs.discount_rate" for p in after_read.json())
    assert user_id != admin_id


@pytest.mark.asyncio
async def test_a_config_override_keeps_its_description_and_can_be_deleted(
    client: AsyncClient, db: AsyncSession
) -> None:
    _, owner = await _register(client, "cfg-delete-owner@example.com")
    member_id, member = await _register(client, "cfg-delete-member@example.com")
    ws_id = await _first_workspace_id(client, owner)
    await workspace_repository.add_member(db, ws_id, member_id, WorkspaceRole.MEMBER)
    url = "/api/v1/config/tariffs.flat_import_eur_kwh"
    scope = {"scope": "workspace", "scope_id": ws_id}

    await client.patch(
        url,
        json={**scope, "value_json": 0.28, "description": "Import price"},
        headers=owner,
    )
    changed = await client.patch(url, json={**scope, "value_json": 0.3}, headers=owner)
    assert changed.status_code == 200, changed.text
    assert changed.json()["description"] == "Import price"

    assert (await client.delete(url, params=scope, headers=member)).status_code == 403
    assert (await client.delete(url, params=scope, headers=owner)).status_code == 204
    left = await client.get("/api/v1/config", params=scope, headers=owner)
    assert left.json() == []
    assert (await client.delete(url, params=scope, headers=owner)).status_code == 404


# ---------------------------------------------------------------------------
# Config endpoints — workspace scope (membership + role enforcement)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_config_workspace_scope_tenant_isolation_and_roles(
    client: AsyncClient,
    db: AsyncSession,
) -> None:
    """Workspace config enforces membership for reads and ADMIN/OWNER for writes."""
    _, owner_headers = await _register(client, "cfg-ws-owner@example.com")
    admin_id, admin_headers = await _register(client, "cfg-ws-admin@example.com")
    member_id, member_headers = await _register(client, "cfg-ws-member@example.com")
    viewer_id, viewer_headers = await _register(client, "cfg-ws-viewer@example.com")
    _, outsider_headers = await _register(client, "cfg-ws-outsider@example.com")

    ws_id = await _first_workspace_id(client, owner_headers)

    await workspace_repository.add_member(db, ws_id, admin_id, WorkspaceRole.ADMIN)
    await workspace_repository.add_member(db, ws_id, member_id, WorkspaceRole.MEMBER)
    await workspace_repository.add_member(db, ws_id, viewer_id, WorkspaceRole.VIEWER)

    # OWNER can write and read
    owner_write = await client.patch(
        "/api/v1/config/tariffs.flat_import_eur_kwh",
        json={"scope": "workspace", "scope_id": ws_id, "value_json": 0.28},
        headers=owner_headers,
    )
    assert owner_write.status_code == 200, owner_write.text

    # Workspace ADMIN can write and read
    admin_write = await client.patch(
        "/api/v1/config/tariffs.flat_export_eur_kwh",
        json={"scope": "workspace", "scope_id": ws_id, "value_json": 0.09},
        headers=admin_headers,
    )
    assert admin_write.status_code == 200, admin_write.text

    # MEMBER and VIEWER can read
    for role_headers in (member_headers, viewer_headers):
        read_resp = await client.get(
            "/api/v1/config",
            params={"scope": "workspace", "scope_id": ws_id},
            headers=role_headers,
        )
        assert read_resp.status_code == 200
        keys = {row["key"] for row in read_resp.json()}
        assert "tariffs.flat_import_eur_kwh" in keys
        assert "tariffs.flat_export_eur_kwh" in keys

    # MEMBER and VIEWER cannot write (403)
    for role_headers in (member_headers, viewer_headers):
        write_resp = await client.patch(
            "/api/v1/config/tariffs.flat_import_eur_kwh",
            json={"scope": "workspace", "scope_id": ws_id, "value_json": 0.99},
            headers=role_headers,
        )
        assert write_resp.status_code == 403

    # Non-member cannot read or write (403)
    outsider_read = await client.get(
        "/api/v1/config",
        params={"scope": "workspace", "scope_id": ws_id},
        headers=outsider_headers,
    )
    assert outsider_read.status_code in (403, 404)

    outsider_write = await client.patch(
        "/api/v1/config/tariffs.flat_import_eur_kwh",
        json={"scope": "workspace", "scope_id": ws_id, "value_json": 0.01},
        headers=outsider_headers,
    )
    assert outsider_write.status_code in (403, 404)

    # Nonexistent workspace returns 404
    missing_read = await client.get(
        "/api/v1/config",
        params={"scope": "workspace", "scope_id": 999999},
        headers=owner_headers,
    )
    assert missing_read.status_code == 404

    missing_write = await client.patch(
        "/api/v1/config/tariffs.flat_import_eur_kwh",
        json={"scope": "workspace", "scope_id": 999999, "value_json": 0.1},
        headers=owner_headers,
    )
    assert missing_write.status_code == 404


# ---------------------------------------------------------------------------
# Config endpoints — environment scope (owner isolation)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_config_environment_scope_owner_isolation(
    client: AsyncClient,
) -> None:
    """Environment config allows owner read/write and returns 404 to foreign users."""
    _, owner_headers = await _register(client, "cfg-env-owner@example.com")
    _, other_headers = await _register(client, "cfg-env-other@example.com")

    env_id = await _create_environment(client, owner_headers)

    # Owner can write
    owner_write = await client.patch(
        "/api/v1/config/heating.t_set_default",
        json={"scope": "environment", "scope_id": env_id, "value_json": 21.0},
        headers=owner_headers,
    )
    assert owner_write.status_code == 200, owner_write.text
    assert owner_write.json()["value_json"] == 21.0

    # Owner can read
    owner_read = await client.get(
        "/api/v1/config",
        params={"scope": "environment", "scope_id": env_id},
        headers=owner_headers,
    )
    assert owner_read.status_code == 200
    assert any(p["key"] == "heating.t_set_default" for p in owner_read.json())

    # Foreign user gets 404 on read and write (no ID enumeration)
    other_read = await client.get(
        "/api/v1/config",
        params={"scope": "environment", "scope_id": env_id},
        headers=other_headers,
    )
    assert other_read.status_code == 404

    other_write = await client.patch(
        "/api/v1/config/heating.t_set_default",
        json={"scope": "environment", "scope_id": env_id, "value_json": 15.0},
        headers=other_headers,
    )
    assert other_write.status_code == 404

    # Nonexistent environment returns 404
    missing_read = await client.get(
        "/api/v1/config",
        params={"scope": "environment", "scope_id": 999999},
        headers=owner_headers,
    )
    assert missing_read.status_code == 404


# ---------------------------------------------------------------------------
# Config endpoints — scope & scope_id validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {"scope": "invalid"},
        {"scope": "lec", "scope_id": 1},
        {"scope": "building", "scope_id": 1},
        {"scope": "global", "scope_id": 1},
        {"scope": "workspace"},
        {"scope": "workspace", "scope_id": 0},
        {"scope": "workspace", "scope_id": -1},
        {"scope": "environment"},
        {"scope": "environment", "scope_id": 0},
        {"scope": "environment", "scope_id": -3},
    ],
)
async def test_config_get_rejects_invalid_scope_or_scope_id(
    auth_client: AsyncClient,
    params: dict[str, Any],
) -> None:
    """GET /api/v1/config rejects unknown scopes and invalid scope_id combinations."""
    resp = await auth_client.get("/api/v1/config", params=params)
    assert resp.status_code in (400, 422)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"scope": "invalid", "scope_id": 1, "value_json": 1},
        {"scope": "lec", "scope_id": 1, "value_json": 1},
        {"scope": "global", "scope_id": 1, "value_json": 1},
        {"scope": "workspace", "value_json": 1},
        {"scope": "workspace", "scope_id": 0, "value_json": 1},
        {"scope": "workspace", "scope_id": -1, "value_json": 1},
        {"scope": "environment", "value_json": 1},
        {"scope": "environment", "scope_id": 0, "value_json": 1},
        {"scope": "environment", "scope_id": -2, "value_json": 1},
    ],
)
async def test_config_patch_rejects_invalid_scope_or_scope_id(
    auth_client: AsyncClient,
    body: dict[str, Any],
) -> None:
    """PATCH /api/v1/config/{key} rejects unknown scopes and invalid scope_id combinations."""
    resp = await auth_client.patch("/api/v1/config/test.param", json=body)
    assert resp.status_code in (400, 422)
