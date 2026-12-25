"""Cross-tenant IDOR and authorization isolation integration matrix.

Verifies against live PostgreSQL (zero mocked DB) that an authenticated
``intruder_b`` in Workspace B cannot read, list, mutate, trigger, hijack via
foreign-key injection, or delete ``owner_a``'s private resources in Workspace A
across all core API endpoints, and that ``owner_a``'s persisted records remain
intact after every cross-tenant attempt.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.algorithm_comparison import AlgorithmComparison
from app.models.asset import Asset
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import (
    ComparisonStatus,
    InviteStatus,
    ProfileKind,
    SimulationStatus,
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.lec import LEC
from app.models.notification import Notification
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.workspace import Workspace, WorkspaceInvite, WorkspaceMember
from tests.conftest import TestSession

DENIED_STATUSES = frozenset({403, 404})


@dataclass
class RequestSpec:
    """Lazy HTTP request specification executed sequentially inside assertions."""

    label: str
    method: str
    url: str
    json: dict[str, Any] | None = None
    files: dict[str, tuple[str, bytes, str]] | None = None


@dataclass
class TenantHierarchy:
    """Two isolated tenants with full seeded core resource hierarchies."""

    owner_id: int
    owner_headers: dict[str, str]
    ws_a: int
    invite_a_id: int
    invite_a_token: str
    env_a: int
    run_a: int
    bldg_a: int
    asset_a: int
    lec_a: int
    scen_a: int
    strat_a: int
    sim_a: int
    comp_a: int
    notif_a: int

    intruder_id: int
    intruder_headers: dict[str, str]
    ws_b: int
    env_b: int
    bldg_b: int
    asset_b: int
    lec_b: int
    scen_b: int


async def _register_user(
    client: AsyncClient,
    *,
    email: str,
    name: str,
) -> tuple[int, dict[str, str], int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "name": name},
    )
    assert resp.status_code == 201, f"register {email} failed: {resp.text}"
    body = resp.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    ws_resp = await client.get("/api/v1/workspaces", headers=headers)
    assert ws_resp.status_code == 200, ws_resp.text
    workspaces = ws_resp.json()
    assert len(workspaces) >= 1, "personal workspace must be created on registration"
    return int(body["id"]), headers, int(workspaces[0]["id"])


async def _assert_all_denied(
    client: AsyncClient,
    headers: dict[str, str],
    specs: list[RequestSpec],
) -> None:
    """Execute each cross-tenant request lazily and assert 403 or 404."""
    for spec in specs:
        kwargs: dict[str, Any] = {"headers": headers}
        if spec.json is not None:
            kwargs["json"] = spec.json
        if spec.files is not None:
            kwargs["files"] = {
                field: (fname, BytesIO(data), content_type)
                for field, (fname, data, content_type) in spec.files.items()
            }
        resp = await client.request(spec.method, spec.url, **kwargs)
        assert resp.status_code in DENIED_STATUSES, (
            f"IDOR / tenant leak on {spec.label} ({spec.method} {spec.url}): "
            f"expected 403 or 404, got {resp.status_code} ({resp.text[:300]})"
        )


async def _seed_two_tenants(client: AsyncClient) -> TenantHierarchy:
    """Provision owner_a + intruder_b and seed both resource hierarchies in PostgreSQL."""
    owner_id, owner_headers, ws_a = await _register_user(
        client, email="owner-a@tenant-a.example", name="OwnerA Secret"
    )
    intruder_id, intruder_headers, ws_b = await _register_user(
        client, email="intruder-b@tenant-b.example", name="IntruderB"
    )
    assert ws_a != ws_b

    # Owner A workspace invite intended for a colleague (not intruder_b)
    invite_resp = await client.post(
        f"/api/v1/workspaces/{ws_a}/invites",
        headers=owner_headers,
        json={"email": "colleague-a@tenant-a.example", "role": "MEMBER"},
    )
    assert invite_resp.status_code == 201, invite_resp.text
    invite_a_id = int(invite_resp.json()["id"])
    async with TestSession() as session:
        invite_row = (
            await session.execute(
                select(WorkspaceInvite).where(WorkspaceInvite.id == invite_a_id)
            )
        ).scalar_one()
        invite_a_token = str(invite_row.token)

    # Owner A environment
    env_a_resp = await client.post(
        "/api/v1/environments",
        headers=owner_headers,
        json={
            "name": "OwnerA Private Environment",
            "description": "Confidential site",
            "environment_type": "LEC",
            "country": "NL",
            "latitude": 52.37,
            "longitude": 4.89,
        },
    )
    assert env_a_resp.status_code == 201, env_a_resp.text
    env_a = int(env_a_resp.json()["id"])

    # Owner A building
    bldg_a_resp = await client.post(
        f"/api/v1/environments/{env_a}/buildings",
        headers=owner_headers,
        json={
            "name": "OwnerA HQ Building",
            "building_type": "OFFICE",
            "floor_area_m2": 1200.0,
            "num_floors": 3,
            "electricity_demand_kwh_m2_yr": 95.0,
        },
    )
    assert bldg_a_resp.status_code == 201, bldg_a_resp.text
    bldg_a = int(bldg_a_resp.json()["id"])

    # Owner A asset attached to bldg_a
    asset_a_resp = await client.post(
        f"/api/v1/environments/{env_a}/assets",
        headers=owner_headers,
        json={
            "name": "OwnerA Solar Array",
            "asset_type": "SOLAR_PV",
            "capacity_kw": 50.0,
            "building_id": bldg_a,
        },
    )
    assert asset_a_resp.status_code == 201, asset_a_resp.text
    asset_a = int(asset_a_resp.json()["id"])

    # Owner A LEC with bldg_a assigned
    lec_a_resp = await client.post(
        f"/api/v1/environments/{env_a}/lecs",
        headers=owner_headers,
        json={
            "name": "OwnerA Community Grid",
            "description": "Private LEC",
            "transformer_capacity_kw": 250.0,
        },
    )
    assert lec_a_resp.status_code == 201, lec_a_resp.text
    lec_a = int(lec_a_resp.json()["id"])

    assign_resp = await client.post(
        f"/api/v1/lecs/{lec_a}/buildings",
        headers=owner_headers,
        json={"building_id": bldg_a},
    )
    assert assign_resp.status_code == 200, assign_resp.text

    # Owner A scenario + strategy
    scen_a_resp = await client.post(
        f"/api/v1/environments/{env_a}/scenarios",
        headers=owner_headers,
        json={"name": "OwnerA Scenario", "strategy": "SELF_CONSUMPTION"},
    )
    assert scen_a_resp.status_code == 201, scen_a_resp.text
    scen_a = int(scen_a_resp.json()["id"])

    strat_a_resp = await client.post(
        f"/api/v1/scenarios/{scen_a}/strategies",
        headers=owner_headers,
        json={
            "name": "OwnerA Building Strategy",
            "scope": "BUILDING",
            "building_id": bldg_a,
            "algorithm": "RULE_BASED",
            "parameters": {"target": "cost"},
        },
    )
    assert strat_a_resp.status_code == 201, strat_a_resp.text
    strat_a = int(strat_a_resp.json()["id"])

    # Seed DB-backed records that normally require Celery/solver execution:
    # building timeseries profiles, environment_run, simulation, comparison, notification
    async with TestSession() as session:
        session.add_all(
            [
                BuildingTimeSeries(
                    building_id=bldg_a,
                    kind=ProfileKind.DEMAND,
                    year=2021,
                    values=[10.0] * 24,
                    row_count=24,
                ),
                BuildingTimeSeries(
                    building_id=bldg_a,
                    kind=ProfileKind.PV,
                    year=2021,
                    values=[4.0] * 24,
                    row_count=24,
                ),
            ]
        )

        env_run = EnvironmentRun(
            environment_id=env_a,
            status=SimulationStatus.COMPLETED,
            algorithm="troef_rule_based",
            selected_simulation_ids=["sim-row-1"],
            input_metadata_snapshot={"source": "owner_a"},
            result_summary={"total_cost_eur": 123.45},
        )
        session.add(env_run)

        sim = Simulation(
            strategy_id=strat_a,
            status=SimulationStatus.COMPLETED,
            algorithm_used="rule_based",
            horizon_hours=24,
            dispatch=[{"hour": 0, "battery_kw": 2.5, "grid_kw": 1.5}],
            kpis={"total_cost": 15.5, "self_consumption_rate": 0.75},
            forecast_data={"price_forecast": [0.20, 0.30]},
            solve_time_s=0.42,
        )
        session.add(sim)

        comp = AlgorithmComparison(
            building_id=bldg_a,
            year=2021,
            pv_factor=1.5,
            bat_capacity_kwh=100.0,
            bat_power_kw=50.0,
            soc_min=0.2,
            soc_max=0.9,
            soc_initial=0.5,
            charge_efficiency=0.95,
            discharge_efficiency=0.95,
            power_contract_kw=100.0,
            status=ComparisonStatus.COMPLETED,
            rule_based_dispatch={"demand": [10.0, 12.0]},
            milp_dispatch={"demand": [10.0, 12.0]},
            mpc_dispatch={"demand": [10.0, 12.0]},
            rule_based_kpis={"total_cost": 50.0},
            milp_kpis={"total_cost": 45.0},
            mpc_kpis={"total_cost": 47.0},
        )
        session.add(comp)

        notif = Notification(
            user_id=owner_id,
            workspace_id=ws_a,
            type="simulation",
            title="OwnerA Private Alert",
            body="Confidential simulation complete",
            metadata_={"simulation": "owner_a"},
            read=False,
        )
        session.add(notif)

        await session.commit()
        await session.refresh(env_run)
        await session.refresh(sim)
        await session.refresh(comp)
        await session.refresh(notif)

        run_a = int(env_run.id)
        sim_a = int(sim.id)
        comp_a = int(comp.id)
        notif_a = int(notif.id)

    # Intruder B parallel resources (for cross-tenant FK injection attacks)
    env_b_resp = await client.post(
        "/api/v1/environments",
        headers=intruder_headers,
        json={
            "name": "IntruderB Environment",
            "environment_type": "LEC",
            "country": "NL",
        },
    )
    assert env_b_resp.status_code == 201, env_b_resp.text
    env_b = int(env_b_resp.json()["id"])

    bldg_b_resp = await client.post(
        f"/api/v1/environments/{env_b}/buildings",
        headers=intruder_headers,
        json={
            "name": "IntruderB Building",
            "building_type": "OFFICE",
            "floor_area_m2": 500.0,
        },
    )
    assert bldg_b_resp.status_code == 201, bldg_b_resp.text
    bldg_b = int(bldg_b_resp.json()["id"])

    asset_b_resp = await client.post(
        f"/api/v1/environments/{env_b}/assets",
        headers=intruder_headers,
        json={
            "name": "IntruderB Battery",
            "asset_type": "BATTERY",
            "capacity_kw": 25.0,
            "storage_kwh": 50.0,
            "building_id": bldg_b,
        },
    )
    assert asset_b_resp.status_code == 201, asset_b_resp.text
    asset_b = int(asset_b_resp.json()["id"])

    lec_b_resp = await client.post(
        f"/api/v1/environments/{env_b}/lecs",
        headers=intruder_headers,
        json={"name": "IntruderB LEC", "transformer_capacity_kw": 100.0},
    )
    assert lec_b_resp.status_code == 201, lec_b_resp.text
    lec_b = int(lec_b_resp.json()["id"])

    scen_b_resp = await client.post(
        f"/api/v1/environments/{env_b}/scenarios",
        headers=intruder_headers,
        json={"name": "IntruderB Scenario", "strategy": "BALANCED"},
    )
    assert scen_b_resp.status_code == 201, scen_b_resp.text
    scen_b = int(scen_b_resp.json()["id"])

    return TenantHierarchy(
        owner_id=owner_id,
        owner_headers=owner_headers,
        ws_a=ws_a,
        invite_a_id=invite_a_id,
        invite_a_token=invite_a_token,
        env_a=env_a,
        run_a=run_a,
        bldg_a=bldg_a,
        asset_a=asset_a,
        lec_a=lec_a,
        scen_a=scen_a,
        strat_a=strat_a,
        sim_a=sim_a,
        comp_a=comp_a,
        notif_a=notif_a,
        intruder_id=intruder_id,
        intruder_headers=intruder_headers,
        ws_b=ws_b,
        env_b=env_b,
        bldg_b=bldg_b,
        asset_b=asset_b,
        lec_b=lec_b,
        scen_b=scen_b,
    )


@pytest.mark.asyncio
async def test_workspace_isolation_and_invite_hijacking(client: AsyncClient) -> None:
    """Workspace CRUD, member management, and invite redemption enforce tenant isolation."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can read own workspace
    assert (
        await client.get(f"/api/v1/workspaces/{t.ws_a}", headers=t.owner_headers)
    ).status_code == 200

    # List isolation
    listed = await client.get("/api/v1/workspaces", headers=t.intruder_headers)
    assert listed.status_code == 200
    assert t.ws_a not in {int(row["id"]) for row in listed.json()}

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec("GET workspace", "GET", f"/api/v1/workspaces/{t.ws_a}"),
            RequestSpec(
                "PATCH workspace",
                "PATCH",
                f"/api/v1/workspaces/{t.ws_a}",
                json={"name": "Pwned Workspace"},
            ),
            RequestSpec("DELETE workspace", "DELETE", f"/api/v1/workspaces/{t.ws_a}"),
            RequestSpec(
                "GET workspace members",
                "GET",
                f"/api/v1/workspaces/{t.ws_a}/members",
            ),
            RequestSpec(
                "PATCH workspace member role",
                "PATCH",
                f"/api/v1/workspaces/{t.ws_a}/members/{t.owner_id}",
                json={"role": "VIEWER"},
            ),
            RequestSpec(
                "DELETE workspace member",
                "DELETE",
                f"/api/v1/workspaces/{t.ws_a}/members/{t.owner_id}",
            ),
            RequestSpec(
                "POST workspace invite",
                "POST",
                f"/api/v1/workspaces/{t.ws_a}/invites",
                json={"email": "intruder-b@tenant-b.example", "role": "ADMIN"},
            ),
            RequestSpec(
                "GET workspace invites",
                "GET",
                f"/api/v1/workspaces/{t.ws_a}/invites",
            ),
            RequestSpec(
                "DELETE workspace invite",
                "DELETE",
                f"/api/v1/workspaces/{t.ws_a}/invites/{t.invite_a_id}",
            ),
            RequestSpec(
                "POST resend workspace invite",
                "POST",
                f"/api/v1/workspaces/{t.ws_a}/invites/{t.invite_a_id}/resend",
            ),
            RequestSpec(
                "POST accept invite issued for another email",
                "POST",
                f"/api/v1/invites/{t.invite_a_token}/accept",
            ),
        ],
    )

    # DB integrity: workspace untouched, owner still OWNER, intruder not a member, invite PENDING
    async with TestSession() as session:
        ws = (
            await session.execute(select(Workspace).where(Workspace.id == t.ws_a))
        ).scalar_one_or_none()
        assert ws is not None
        assert ws.name != "Pwned Workspace"

        owner_member = (
            await session.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == t.ws_a,
                    WorkspaceMember.user_id == t.owner_id,
                )
            )
        ).scalar_one_or_none()
        assert owner_member is not None
        assert owner_member.role == WorkspaceRole.OWNER

        intruder_member = (
            await session.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == t.ws_a,
                    WorkspaceMember.user_id == t.intruder_id,
                )
            )
        ).scalar_one_or_none()
        assert intruder_member is None

        invite = (
            await session.execute(
                select(WorkspaceInvite).where(WorkspaceInvite.id == t.invite_a_id)
            )
        ).scalar_one_or_none()
        assert invite is not None
        assert invite.status == InviteStatus.PENDING

    # Positive regression check: the intended invitee CAN accept the invite
    _, colleague_headers, _ = await _register_user(
        client, email="colleague-a@tenant-a.example", name="Colleague A"
    )
    accept_ok = await client.post(
        f"/api/v1/invites/{t.invite_a_token}/accept",
        headers=colleague_headers,
    )
    assert accept_ok.status_code == 200, accept_ok.text
    assert int(accept_ok.json()["workspace_id"]) == t.ws_a


@pytest.mark.asyncio
async def test_environment_and_run_export_isolation(client: AsyncClient) -> None:
    """Environment CRUD, list, files, runs, exports, sizing, and recommendations are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can access own environment and run
    assert (
        await client.get(f"/api/v1/environments/{t.env_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/environments/{t.env_a}/runs/{t.run_a}", headers=t.owner_headers
        )
    ).status_code == 200

    # List isolation
    listed = await client.get("/api/v1/environments", headers=t.intruder_headers)
    assert listed.status_code == 200
    assert t.env_a not in {int(row["id"]) for row in listed.json()}

    csv_bytes = b"timestamp,demand_kw\n2021-01-01 00:00:00,10.0\n"
    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec("GET environment", "GET", f"/api/v1/environments/{t.env_a}"),
            RequestSpec(
                "PATCH environment",
                "PATCH",
                f"/api/v1/environments/{t.env_a}",
                json={"name": "Pwned Environment"},
            ),
            RequestSpec(
                "DELETE environment", "DELETE", f"/api/v1/environments/{t.env_a}"
            ),
            RequestSpec(
                "GET environment weather",
                "GET",
                f"/api/v1/environments/{t.env_a}/weather",
            ),
            RequestSpec(
                "GET environment files",
                "GET",
                f"/api/v1/environments/{t.env_a}/files",
            ),
            RequestSpec(
                "POST environment demand file",
                "POST",
                f"/api/v1/environments/{t.env_a}/files/demand",
                files={"file": ("demand.csv", csv_bytes, "text/csv")},
            ),
            RequestSpec(
                "POST environment run",
                "POST",
                f"/api/v1/environments/{t.env_a}/runs",
                json={"algorithm": "troef_rule_based"},
            ),
            RequestSpec(
                "GET environment runs",
                "GET",
                f"/api/v1/environments/{t.env_a}/runs",
            ),
            RequestSpec(
                "GET environment run detail",
                "GET",
                f"/api/v1/environments/{t.env_a}/runs/{t.run_a}",
            ),
            RequestSpec(
                "GET environment run battery flows",
                "GET",
                f"/api/v1/environments/{t.env_a}/runs/{t.run_a}/battery-flows"
                "?simulation_id=1",
            ),
            RequestSpec(
                "GET environment run export",
                "GET",
                f"/api/v1/environments/{t.env_a}/runs/{t.run_a}/export",
            ),
            RequestSpec(
                "GET export assets.csv",
                "GET",
                f"/api/v1/environments/{t.env_a}/export/assets.csv",
            ),
            RequestSpec(
                "GET export buildings.csv",
                "GET",
                f"/api/v1/environments/{t.env_a}/export/buildings.csv",
            ),
            RequestSpec(
                "POST sizing recommend",
                "POST",
                f"/api/v1/environments/{t.env_a}/sizing/recommend",
            ),
            RequestSpec(
                "GET algorithm recommendation",
                "GET",
                f"/api/v1/environments/{t.env_a}/recommendation",
            ),
        ],
    )

    # DB integrity: env_a unmodified and no extra runs created
    async with TestSession() as session:
        env = (
            await session.execute(select(Environment).where(Environment.id == t.env_a))
        ).scalar_one_or_none()
        assert env is not None
        assert env.name == "OwnerA Private Environment"
        runs = (
            (
                await session.execute(
                    select(EnvironmentRun).where(
                        EnvironmentRun.environment_id == t.env_a
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(runs) == 1


@pytest.mark.asyncio
async def test_building_parameters_and_profiles_isolation(client: AsyncClient) -> None:
    """Building CRUD, scoped parameters, timeseries profiles, and CSV endpoints are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can access building & profiles
    assert (
        await client.get(f"/api/v1/buildings/{t.bldg_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/buildings/{t.bldg_a}/profiles", headers=t.owner_headers
        )
    ).status_code == 200

    csv_bytes = b"timestamp,demand_kw\n2021-01-01 00:00:00,10.0\n"
    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET environment buildings",
                "GET",
                f"/api/v1/environments/{t.env_a}/buildings",
            ),
            RequestSpec(
                "POST environment building",
                "POST",
                f"/api/v1/environments/{t.env_a}/buildings",
                json={
                    "name": "Injected Building",
                    "building_type": "OFFICE",
                    "floor_area_m2": 100.0,
                },
            ),
            RequestSpec("GET building", "GET", f"/api/v1/buildings/{t.bldg_a}"),
            RequestSpec(
                "PATCH building",
                "PATCH",
                f"/api/v1/buildings/{t.bldg_a}",
                json={"name": "Pwned Building"},
            ),
            RequestSpec("DELETE building", "DELETE", f"/api/v1/buildings/{t.bldg_a}"),
            RequestSpec(
                "GET building parameters",
                "GET",
                f"/api/v1/buildings/{t.bldg_a}/parameters",
            ),
            RequestSpec(
                "PUT building parameters",
                "PUT",
                f"/api/v1/buildings/{t.bldg_a}/parameters",
                json={"parameters": {"grid_import_price_eur_kwh": 99.0}},
            ),
            RequestSpec(
                "GET building profiles",
                "GET",
                f"/api/v1/buildings/{t.bldg_a}/profiles",
            ),
            RequestSpec(
                "POST building demand profile",
                "POST",
                f"/api/v1/buildings/{t.bldg_a}/profiles/demand",
                files={"file": ("demand.csv", csv_bytes, "text/csv")},
            ),
            RequestSpec(
                "POST building pv profile",
                "POST",
                f"/api/v1/buildings/{t.bldg_a}/profiles/pv",
                files={"file": ("pv.csv", csv_bytes, "text/csv")},
            ),
            RequestSpec(
                "DELETE building profile",
                "DELETE",
                f"/api/v1/buildings/{t.bldg_a}/profiles/demand/2021",
            ),
            RequestSpec(
                "POST csv demand-profile with foreign building_id",
                "POST",
                f"/api/v1/csv/demand-profile?building_id={t.bldg_a}",
                files={"file": ("demand.csv", csv_bytes, "text/csv")},
            ),
            RequestSpec(
                "POST csv pv-generation with foreign building_id",
                "POST",
                f"/api/v1/csv/pv-generation?building_id={t.bldg_a}",
                files={"file": ("pv.csv", csv_bytes, "text/csv")},
            ),
        ],
    )

    # DB integrity: bldg_a and both timeseries profiles untouched
    async with TestSession() as session:
        bldg = (
            await session.execute(select(Building).where(Building.id == t.bldg_a))
        ).scalar_one_or_none()
        assert bldg is not None
        assert bldg.name == "OwnerA HQ Building"

        series = (
            (
                await session.execute(
                    select(BuildingTimeSeries).where(
                        BuildingTimeSeries.building_id == t.bldg_a
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(series) == 2


@pytest.mark.asyncio
async def test_asset_isolation_and_cross_tenant_reassignment_blocked(
    client: AsyncClient,
) -> None:
    """Asset CRUD, listings, parameters, and cross-tenant building_id reassignment are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can access & update own asset with own building_id
    assert (
        await client.get(f"/api/v1/assets/{t.asset_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/v1/assets/{t.asset_a}",
            headers=t.owner_headers,
            json={"building_id": t.bldg_a},
        )
    ).status_code == 200

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET environment assets",
                "GET",
                f"/api/v1/environments/{t.env_a}/assets",
            ),
            RequestSpec(
                "POST environment asset",
                "POST",
                f"/api/v1/environments/{t.env_a}/assets",
                json={
                    "name": "Injected Solar",
                    "asset_type": "SOLAR_PV",
                    "capacity_kw": 10.0,
                    "building_id": t.bldg_a,
                },
            ),
            RequestSpec(
                "GET global assets by foreign building_id",
                "GET",
                f"/api/v1/assets?building_id={t.bldg_a}",
            ),
            RequestSpec(
                "GET global assets by foreign environment_id",
                "GET",
                f"/api/v1/assets?environment_id={t.env_a}",
            ),
            RequestSpec(
                "POST global asset on foreign building_id",
                "POST",
                "/api/v1/assets",
                json={
                    "name": "Injected Global Asset",
                    "asset_type": "SOLAR_PV",
                    "capacity_kw": 10.0,
                    "building_id": t.bldg_a,
                },
            ),
            RequestSpec("GET asset", "GET", f"/api/v1/assets/{t.asset_a}"),
            RequestSpec(
                "PATCH asset",
                "PATCH",
                f"/api/v1/assets/{t.asset_a}",
                json={"name": "Pwned Asset", "capacity_kw": 999.0},
            ),
            RequestSpec("DELETE asset", "DELETE", f"/api/v1/assets/{t.asset_a}"),
            RequestSpec(
                "GET asset parameters",
                "GET",
                f"/api/v1/assets/{t.asset_a}/parameters",
            ),
            RequestSpec(
                "PUT asset parameters",
                "PUT",
                f"/api/v1/assets/{t.asset_a}/parameters",
                json={"parameters": {"inverter_efficiency": 0.1}},
            ),
            RequestSpec(
                "PATCH own asset with foreign building_id (cross-tenant FK injection)",
                "PATCH",
                f"/api/v1/assets/{t.asset_b}",
                json={"building_id": t.bldg_a},
            ),
        ],
    )

    # DB integrity: owner_a's asset unmodified AND intruder_b's asset not attached to bldg_a
    async with TestSession() as session:
        asset_a = (
            await session.execute(select(Asset).where(Asset.id == t.asset_a))
        ).scalar_one_or_none()
        assert asset_a is not None
        assert asset_a.name == "OwnerA Solar Array"
        assert asset_a.capacity_kw == 50.0

        asset_b = (
            await session.execute(select(Asset).where(Asset.id == t.asset_b))
        ).scalar_one_or_none()
        assert asset_b is not None
        assert asset_b.building_id == t.bldg_b


@pytest.mark.asyncio
async def test_lec_isolation_and_cross_tenant_building_hijack_blocked(
    client: AsyncClient,
) -> None:
    """LEC CRUD, topologies, parameters, and cross-tenant building assignment are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can read own LEC and assign own building
    owner_lec = await client.get(f"/api/v1/lecs/{t.lec_a}", headers=t.owner_headers)
    assert owner_lec.status_code == 200
    assert t.bldg_a in owner_lec.json()["building_ids"]

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET environment lecs",
                "GET",
                f"/api/v1/environments/{t.env_a}/lecs",
            ),
            RequestSpec(
                "POST environment lec",
                "POST",
                f"/api/v1/environments/{t.env_a}/lecs",
                json={"name": "Injected LEC", "transformer_capacity_kw": 50.0},
            ),
            RequestSpec("GET lec", "GET", f"/api/v1/lecs/{t.lec_a}"),
            RequestSpec(
                "PATCH lec",
                "PATCH",
                f"/api/v1/lecs/{t.lec_a}",
                json={"name": "Pwned LEC"},
            ),
            RequestSpec("DELETE lec", "DELETE", f"/api/v1/lecs/{t.lec_a}"),
            RequestSpec(
                "POST add building to foreign lec",
                "POST",
                f"/api/v1/lecs/{t.lec_a}/buildings",
                json={"building_id": t.bldg_b},
            ),
            RequestSpec(
                "DELETE remove building from foreign lec",
                "DELETE",
                f"/api/v1/lecs/{t.lec_a}/buildings/{t.bldg_a}",
            ),
            RequestSpec(
                "GET lec topologies",
                "GET",
                f"/api/v1/lecs/{t.lec_a}/topologies",
            ),
            RequestSpec(
                "PUT lec topologies",
                "PUT",
                f"/api/v1/lecs/{t.lec_a}/topologies",
                json={"topologies": {}},
            ),
            RequestSpec(
                "GET lec parameters",
                "GET",
                f"/api/v1/lecs/{t.lec_a}/parameters",
            ),
            RequestSpec(
                "PUT lec parameters",
                "PUT",
                f"/api/v1/lecs/{t.lec_a}/parameters",
                json={"parameters": {"transformer_limit_kw": 1.0}},
            ),
            RequestSpec(
                "POST hijack foreign building into own LEC (cross-tenant FK injection)",
                "POST",
                f"/api/v1/lecs/{t.lec_b}/buildings",
                json={"building_id": t.bldg_a},
            ),
        ],
    )

    # DB integrity: lec_a unmodified AND bldg_a still belongs to lec_a (not hijacked to lec_b!)
    async with TestSession() as session:
        lec = (
            await session.execute(select(LEC).where(LEC.id == t.lec_a))
        ).scalar_one_or_none()
        assert lec is not None
        assert lec.name == "OwnerA Community Grid"

        bldg = (
            await session.execute(select(Building).where(Building.id == t.bldg_a))
        ).scalar_one_or_none()
        assert bldg is not None
        assert bldg.lec_id == t.lec_a


@pytest.mark.asyncio
async def test_scenario_and_strategy_isolation_and_cross_tenant_target_blocked(
    client: AsyncClient,
) -> None:
    """Scenario & strategy CRUD, comparison, and cross-tenant building/LEC targeting are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can read own scenario & strategies and create a same-tenant LEC strategy
    assert (
        await client.get(f"/api/v1/scenarios/{t.scen_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/scenarios/{t.scen_a}/strategies", headers=t.owner_headers
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/v1/scenarios/{t.scen_a}/strategies",
            headers=t.owner_headers,
            json={
                "name": "OwnerA Valid LEC Strategy",
                "scope": "LEC",
                "lec_id": t.lec_a,
                "algorithm": "RULE_BASED",
            },
        )
    ).status_code == 201

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET environment scenarios",
                "GET",
                f"/api/v1/environments/{t.env_a}/scenarios",
            ),
            RequestSpec(
                "POST environment scenario",
                "POST",
                f"/api/v1/environments/{t.env_a}/scenarios",
                json={"name": "Injected Scenario", "strategy": "BALANCED"},
            ),
            RequestSpec("GET scenario", "GET", f"/api/v1/scenarios/{t.scen_a}"),
            RequestSpec("DELETE scenario", "DELETE", f"/api/v1/scenarios/{t.scen_a}"),
            RequestSpec(
                "GET compare foreign environment scenarios",
                "GET",
                f"/api/v1/environments/{t.env_a}/scenarios/compare?ids={t.scen_a}",
            ),
            RequestSpec(
                "GET compare foreign scenario via own environment",
                "GET",
                f"/api/v1/environments/{t.env_b}/scenarios/compare?ids={t.scen_a}",
            ),
            RequestSpec(
                "GET foreign scenario strategies",
                "GET",
                f"/api/v1/scenarios/{t.scen_a}/strategies",
            ),
            RequestSpec(
                "POST strategy on foreign scenario",
                "POST",
                f"/api/v1/scenarios/{t.scen_a}/strategies",
                json={
                    "name": "Injected Strategy",
                    "scope": "BUILDING",
                    "building_id": t.bldg_a,
                    "algorithm": "RULE_BASED",
                },
            ),
            RequestSpec(
                "DELETE foreign strategy",
                "DELETE",
                f"/api/v1/strategies/{t.strat_a}",
            ),
            RequestSpec(
                "POST own strategy targeting foreign building_id (cross-tenant FK injection)",
                "POST",
                f"/api/v1/scenarios/{t.scen_b}/strategies",
                json={
                    "name": "Cross-Tenant Building Strategy",
                    "scope": "BUILDING",
                    "building_id": t.bldg_a,
                    "algorithm": "RULE_BASED",
                },
            ),
            RequestSpec(
                "POST own strategy targeting foreign lec_id (cross-tenant FK injection)",
                "POST",
                f"/api/v1/scenarios/{t.scen_b}/strategies",
                json={
                    "name": "Cross-Tenant LEC Strategy",
                    "scope": "LEC",
                    "lec_id": t.lec_a,
                    "algorithm": "RULE_BASED",
                },
            ),
        ],
    )

    # DB integrity: owner_a's scenario & strategy remain intact, and scen_b has 0 hijacked strategies
    async with TestSession() as session:
        scen = (
            await session.execute(select(Scenario).where(Scenario.id == t.scen_a))
        ).scalar_one_or_none()
        assert scen is not None
        assert scen.name == "OwnerA Scenario"

        strat = (
            await session.execute(select(Strategy).where(Strategy.id == t.strat_a))
        ).scalar_one_or_none()
        assert strat is not None

        intruder_strats = (
            (
                await session.execute(
                    select(Strategy).where(Strategy.scenario_id == t.scen_b)
                )
            )
            .scalars()
            .all()
        )
        assert intruder_strats == []


@pytest.mark.asyncio
async def test_simulation_isolation_across_core_xai_compliance_and_rules(
    client: AsyncClient,
) -> None:
    """Simulation CRUD, triggers, streaming, compare, XAI, compliance, and rules are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can read own simulation & detail
    assert (
        await client.get(f"/api/v1/simulations/{t.sim_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/simulations/{t.sim_a}/detail", headers=t.owner_headers
        )
    ).status_code == 200

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET environment simulations",
                "GET",
                f"/api/v1/environments/{t.env_a}/simulations",
            ),
            RequestSpec(
                "POST environment simulation",
                "POST",
                f"/api/v1/environments/{t.env_a}/simulations",
                json={"name": "Injected", "building_id": t.bldg_a},
            ),
            RequestSpec(
                "POST own environment simulation of a foreign building",
                "POST",
                f"/api/v1/environments/{t.env_b}/simulations",
                json={"name": "Injected", "building_id": t.bldg_a},
            ),
            RequestSpec(
                "GET strategy simulations",
                "GET",
                f"/api/v1/strategies/{t.strat_a}/simulations",
            ),
            RequestSpec(
                "POST trigger simulation on foreign strategy",
                "POST",
                f"/api/v1/strategies/{t.strat_a}/simulations",
                json={"horizon_hours": 24},
            ),
            RequestSpec("GET simulation", "GET", f"/api/v1/simulations/{t.sim_a}"),
            RequestSpec(
                "GET simulation status",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/status",
            ),
            RequestSpec(
                "GET simulation detail",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/detail",
            ),
            RequestSpec(
                "GET simulation stream",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/stream",
            ),
            RequestSpec(
                "POST rerun simulation",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/rerun",
            ),
            RequestSpec(
                "DELETE simulation", "DELETE", f"/api/v1/simulations/{t.sim_a}"
            ),
            RequestSpec(
                "POST simulation algorithm compare",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/compare",
                json={"algorithms": ["rule_based", "milp"]},
            ),
            RequestSpec(
                "GET simulation algorithm compare",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/compare",
            ),
            RequestSpec(
                "POST simulation SHAP explanations",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/explanations",
                json={"force_recompute": False},
            ),
            RequestSpec(
                "GET simulation SHAP explanations",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/explanations",
            ),
            RequestSpec(
                "GET simulation SHAP summary",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/explanations/summary",
            ),
            RequestSpec(
                "POST simulation counterfactuals",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/counterfactuals",
                json={"parameter": "battery_capacity", "value": 200.0},
            ),
            RequestSpec(
                "GET simulation counterfactuals",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/counterfactuals",
            ),
            RequestSpec(
                "POST simulation decision override",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/decisions/override",
                json={
                    "override_reason": "Unauthorized tampering",
                    "new_parameters": {"battery_power_kw": 5.0},
                },
            ),
            RequestSpec(
                "GET simulation hourly NL explanation",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/explain/0",
            ),
            RequestSpec(
                "GET simulation compliance report",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/compliance-report",
            ),
            RequestSpec(
                "GET simulation compliance checklist",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/compliance-checklist",
            ),
            RequestSpec(
                "POST simulation extract rules",
                "POST",
                f"/api/v1/simulations/{t.sim_a}/extract-rules",
            ),
            RequestSpec(
                "GET simulation extracted rules",
                "GET",
                f"/api/v1/simulations/{t.sim_a}/extracted-rules",
            ),
        ],
    )

    # DB integrity: simulation untouched (still COMPLETED with original KPIs & dispatch)
    async with TestSession() as session:
        sim = (
            await session.execute(select(Simulation).where(Simulation.id == t.sim_a))
        ).scalar_one_or_none()
        assert sim is not None
        assert sim.status == SimulationStatus.COMPLETED
        assert sim.kpis == {"total_cost": 15.5, "self_consumption_rate": 0.75}
        assert sim.dispatch is not None


@pytest.mark.asyncio
async def test_algorithm_comparison_isolation(client: AsyncClient) -> None:
    """AlgorithmComparison list, creation, detail, dispatch, and delete are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a can access own comparison & dispatch
    assert (
        await client.get(f"/api/v1/comparisons/{t.comp_a}", headers=t.owner_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/v1/comparisons/{t.comp_a}/dispatch", headers=t.owner_headers
        )
    ).status_code == 200

    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "GET building comparisons",
                "GET",
                f"/api/v1/buildings/{t.bldg_a}/comparisons",
            ),
            RequestSpec(
                "POST building comparison",
                "POST",
                f"/api/v1/buildings/{t.bldg_a}/comparisons",
                json={
                    "year": 2021,
                    "pv_factor": 1.0,
                    "bat_capacity_kwh": 100.0,
                    "bat_power_kw": 50.0,
                    "soc_min": 0.2,
                    "soc_max": 0.9,
                    "soc_initial": 0.5,
                    "charge_efficiency": 0.95,
                    "discharge_efficiency": 0.95,
                    "power_contract_kw": 100.0,
                    "mpc_horizon_hours": 24,
                    "mpc_step_hours": 4,
                },
            ),
            RequestSpec("GET comparison", "GET", f"/api/v1/comparisons/{t.comp_a}"),
            RequestSpec(
                "GET comparison dispatch",
                "GET",
                f"/api/v1/comparisons/{t.comp_a}/dispatch",
            ),
            RequestSpec(
                "DELETE comparison", "DELETE", f"/api/v1/comparisons/{t.comp_a}"
            ),
        ],
    )

    # DB integrity: comp_a still exists and untouched
    async with TestSession() as session:
        comp = (
            await session.execute(
                select(AlgorithmComparison).where(AlgorithmComparison.id == t.comp_a)
            )
        ).scalar_one_or_none()
        assert comp is not None
        assert comp.status == ComparisonStatus.COMPLETED


@pytest.mark.asyncio
async def test_notification_and_activity_feed_isolation(client: AsyncClient) -> None:
    """Notification lists, unread counts, mark-read mutations, and activity feed are isolated."""
    t = await _seed_two_tenants(client)

    # Sanity: owner_a sees own notification & activity
    owner_notifs = await client.get("/api/v1/notifications", headers=t.owner_headers)
    assert owner_notifs.status_code == 200
    assert t.notif_a in {int(n["id"]) for n in owner_notifs.json()}

    owner_act = await client.get("/api/v1/activity", headers=t.owner_headers)
    assert owner_act.status_code == 200
    assert owner_act.json()["total"] >= 1

    # Intruder B notifications list & unread count must exclude owner_a's notification
    intruder_notifs = await client.get(
        "/api/v1/notifications", headers=t.intruder_headers
    )
    assert intruder_notifs.status_code == 200
    assert t.notif_a not in {int(n["id"]) for n in intruder_notifs.json()}

    intruder_unread = await client.get(
        "/api/v1/notifications/unread-count", headers=t.intruder_headers
    )
    assert intruder_unread.status_code == 200
    assert intruder_unread.json()["count"] == 0

    # Cross-tenant PATCH on owner_a's notification rejected
    await _assert_all_denied(
        client,
        t.intruder_headers,
        [
            RequestSpec(
                "PATCH notification",
                "PATCH",
                f"/api/v1/notifications/{t.notif_a}",
                json={"read": True},
            ),
        ],
    )

    # mark-all-read by intruder_b must not touch owner_a's notification
    mark_all_resp = await client.post(
        "/api/v1/notifications/mark-all-read", headers=t.intruder_headers
    )
    assert mark_all_resp.status_code == 204

    # Activity feed isolation (unfiltered, filtered by owner_a env, and searched by owner_a name)
    for query in (
        "",
        f"?environment_id={t.env_a}",
        "?q=OwnerA",
        f"?environment_id={t.env_a}&inventory=true",
    ):
        act_resp = await client.get(
            f"/api/v1/activity{query}", headers=t.intruder_headers
        )
        assert act_resp.status_code == 200, act_resp.text
        items = act_resp.json()["items"]
        leaked_ids = {
            (item["object_type"], int(item["object_id"]))
            for item in items
            if (
                item["object_type"] == "environment"
                and int(item["object_id"]) == t.env_a
            )
            or (
                item["object_type"] == "environment_run"
                and int(item["object_id"]) == t.run_a
            )
            or (
                item["object_type"] == "simulation"
                and int(item["object_id"]) == t.sim_a
            )
            or (item.get("environment_id") == t.env_a)
        }
        assert leaked_ids == set(), (
            f"Activity feed leaked owner_a resources: {leaked_ids}"
        )

    # DB integrity: owner_a's notification remains unread
    async with TestSession() as session:
        notif = (
            await session.execute(
                select(Notification).where(Notification.id == t.notif_a)
            )
        ).scalar_one_or_none()
        assert notif is not None
        assert notif.read is False


@pytest.mark.asyncio
async def test_unauthenticated_requests_rejected_across_core_matrix(
    client: AsyncClient,
) -> None:
    """Missing JWT must fail closed (401/403) across every core resource group."""
    t = await _seed_two_tenants(client)

    unauth_endpoints = [
        ("GET", "/api/v1/workspaces"),
        ("GET", f"/api/v1/workspaces/{t.ws_a}"),
        ("GET", "/api/v1/environments"),
        ("GET", f"/api/v1/environments/{t.env_a}"),
        ("GET", f"/api/v1/buildings/{t.bldg_a}"),
        ("GET", f"/api/v1/assets/{t.asset_a}"),
        ("GET", f"/api/v1/lecs/{t.lec_a}"),
        ("GET", f"/api/v1/scenarios/{t.scen_a}"),
        ("GET", f"/api/v1/scenarios/{t.scen_a}/strategies"),
        ("GET", f"/api/v1/simulations/{t.sim_a}"),
        ("GET", f"/api/v1/comparisons/{t.comp_a}"),
        ("GET", "/api/v1/notifications"),
        ("GET", "/api/v1/activity"),
    ]
    for method, path in unauth_endpoints:
        resp = await client.request(method, path)
        assert resp.status_code in (401, 403), (
            f"Unauthenticated {method} {path} returned {resp.status_code}: {resp.text}"
        )
