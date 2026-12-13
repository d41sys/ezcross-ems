"""Integration tests for /api/v1/agent/tools and read-only study-archive execution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.asset import Asset
from app.models.building import Building
from app.models.dataset import Dataset
from app.models.enums import (
    AlgorithmType,
    AssetType,
    BuildingType,
    Country,
    DatasetCategory,
    EnvironmentStatus,
    EnvironmentType,
    FileType,
    ReferenceType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.reference import Reference
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def _get_user_and_workspace(
    db: AsyncSession, email: str
) -> tuple[User, Workspace]:
    user_res = await db.execute(select(User).where(User.email == email))
    user = user_res.scalar_one()
    ws_res = await db.execute(
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
    )
    ws = ws_res.scalar_one()
    return user, ws


async def _seed_user_study(
    db: AsyncSession, *, user: User, workspace: Workspace, env_name: str
) -> dict[str, Any]:
    env = Environment(
        name=env_name,
        environment_type=EnvironmentType.LEC,
        status=EnvironmentStatus.PUBLISHED,
        country=Country.NL,
        user_id=user.id,
        workspace_id=workspace.id,
    )
    db.add(env)
    await db.flush()

    building = Building(
        name=f"{env_name} Hall",
        building_type=BuildingType.OFFICE,
        floor_area_m2=1500.0,
        is_energy_hub=True,
        environment_id=env.id,
    )
    db.add(building)
    await db.flush()

    pv = Asset(
        name="PV Array",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=80.0,
        efficiency=0.95,
        environment_id=env.id,
        building_id=building.id,
    )
    bess = Asset(
        name="BESS Unit",
        asset_type=AssetType.BATTERY,
        capacity_kw=40.0,
        storage_kwh=120.0,
        efficiency=0.92,
        environment_id=env.id,
        building_id=building.id,
    )
    db.add_all([pv, bess])

    scenario = Scenario(
        name="Study Scenario",
        strategy=ScenarioStrategy.BALANCED,
        environment_id=env.id,
    )
    db.add(scenario)
    await db.flush()

    base_strategy = Strategy(
        name="Rule Baseline",
        scenario_id=scenario.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
    )
    milp_strategy = Strategy(
        name="MILP Candidate",
        scenario_id=scenario.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
    )
    db.add_all([base_strategy, milp_strategy])
    await db.flush()

    now = datetime.now(UTC)
    base_sim = Simulation(
        strategy_id=base_strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
        solve_time_s=0.1,
        completed_at=now,
        kpis={
            "total_cost_eur": 300.0,
            "grid_import_kwh": 1000.0,
            "grid_export_kwh": 200.0,
            "self_consumption_pct": 55.0,
            "self_sufficiency_pct": 45.0,
            "peak_import_kw": 90.0,
            "co2_kg": 250.0,
        },
    )
    cand_sim = Simulation(
        strategy_id=milp_strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="MILP",
        horizon_hours=24,
        solve_time_s=0.35,
        completed_at=now,
        kpis={
            "total_cost_eur": 240.0,
            "grid_import_kwh": 820.0,
            "grid_export_kwh": 140.0,
            "self_consumption_pct": 70.0,
            "self_sufficiency_pct": 58.0,
            "peak_import_kw": 70.0,
            "co2_kg": 205.0,
        },
    )
    db.add_all([base_sim, cand_sim])

    dataset = Dataset(
        workspace_id=workspace.id,
        name=f"{env_name} Load Profile",
        file_type=FileType.CSV,
        category=DatasetCategory.DEMAND,
        file_path="/data/load.csv",
        file_size_bytes=2048,
        row_count=8760,
        uploaded_by=user.id,
    )
    ref = Reference(
        workspace_id=workspace.id,
        title=f"{env_name} Benchmark Paper",
        ref_type=ReferenceType.PAPER,
        authors="A. Researcher",
        year=2025,
        doi="10.1000/study",
        created_by=user.id,
    )
    db.add_all([dataset, ref])
    await db.commit()

    return {
        "env": env,
        "base_sim": base_sim,
        "cand_sim": cand_sim,
        "dataset": dataset,
        "ref": ref,
    }


@pytest.mark.asyncio
async def test_list_agent_tools_returns_eight_tools(auth_client: AsyncClient) -> None:
    resp = await auth_client.get("/api/v1/agent/tools")
    assert resp.status_code == 200
    tools = resp.json()
    assert len(tools) == 8
    names = {t["name"] for t in tools}
    assert names == {
        "run_experiment",
        "get_explanation_artifact",
        "get_evidence_block",
        "list_environments",
        "get_environment_summary",
        "list_simulation_runs",
        "compare_runs_baseline_delta",
        "list_study_references",
    }
    by_name = {t["name"]: t for t in tools}
    assert by_name["run_experiment"]["authorization"] == "user_action"
    assert by_name["compare_runs_baseline_delta"]["authorization"] == "auto_read"


@pytest.mark.asyncio
async def test_agent_tools_require_authentication(client: AsyncClient) -> None:
    list_resp = await client.get("/api/v1/agent/tools")
    assert list_resp.status_code == 401

    exec_resp = await client.post(
        "/api/v1/agent/tools/list_environments/execute",
        json={"arguments": {}},
    )
    assert exec_resp.status_code == 401


@pytest.mark.asyncio
async def test_execute_blocks_user_action_tools_and_unknown_tools(
    auth_client: AsyncClient,
) -> None:
    forbidden_resp = await auth_client.post(
        "/api/v1/agent/tools/run_experiment/execute",
        json={
            "arguments": {
                "engine_id": "highs",
                "service": "optimisation",
                "algorithm_ids": ["MILP"],
                "kpi_ids": ["total_cost_eur"],
            }
        },
    )
    assert forbidden_resp.status_code == 403

    not_found_resp = await auth_client.post(
        "/api/v1/agent/tools/nonexistent_tool/execute",
        json={"arguments": {}},
    )
    assert not_found_resp.status_code == 404

    invalid_args_resp = await auth_client.post(
        "/api/v1/agent/tools/list_environments/execute",
        json={"arguments": {"unexpected_field": 123}},
    )
    assert invalid_args_resp.status_code == 422

    bad_limit_resp = await auth_client.post(
        "/api/v1/agent/tools/list_environments/execute",
        json={"arguments": {"limit": 999}},
    )
    assert bad_limit_resp.status_code == 422

    unimpl_resp = await auth_client.post(
        "/api/v1/agent/tools/get_evidence_block/execute",
        json={"arguments": {"artifact_id": 1, "block_id": "b1"}},
    )
    assert unimpl_resp.status_code == 422


@pytest.mark.asyncio
async def test_execute_all_five_study_archive_tools_and_idor_isolation(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    user_a_email = getattr(auth_client, "_test_user_email")
    user_a, ws_a = await _get_user_and_workspace(db, user_a_email)
    study_a = await _seed_user_study(
        db, user=user_a, workspace=ws_a, env_name="TUe Campus"
    )

    # Register a second distinct user with their own data
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as other_client:
        reg_resp = await other_client.post(
            "/api/v1/auth/register",
            json={
                "email": "second-tenant@example.com",
                "password": "testpassword123",
                "name": "Second Tenant",
            },
        )
        assert reg_resp.status_code == 201

    user_b, ws_b = await _get_user_and_workspace(db, "second-tenant@example.com")
    study_b = await _seed_user_study(
        db, user=user_b, workspace=ws_b, env_name="Other Tenant Site"
    )

    # 1. list_environments
    r1 = await auth_client.post(
        "/api/v1/agent/tools/list_environments/execute",
        json={"arguments": {"country": "NL", "limit": 10}},
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["tool_name"] == "list_environments"
    assert body1["authorization"] == "auto_read"
    assert body1["duration_s"] >= 0.0
    assert body1["result"]["total"] == 1
    assert body1["result"]["environments"][0]["name"] == "TUe Campus"

    # 2. get_environment_summary (own vs foreign)
    r2_own = await auth_client.post(
        "/api/v1/agent/tools/get_environment_summary/execute",
        json={"arguments": {"environment_id": study_a["env"].id}},
    )
    assert r2_own.status_code == 200
    assert r2_own.json()["result"]["found"] is True
    assert r2_own.json()["result"]["totals"]["total_pv_kw"] == 80.0
    assert r2_own.json()["result"]["totals"]["total_bess_kwh"] == 120.0

    r2_foreign = await auth_client.post(
        "/api/v1/agent/tools/get_environment_summary/execute",
        json={"arguments": {"environment_id": study_b["env"].id}},
    )
    assert r2_foreign.status_code == 200
    assert r2_foreign.json()["result"]["found"] is False
    assert r2_foreign.json()["result"]["environment"] is None

    # 3. list_simulation_runs
    r3 = await auth_client.post(
        "/api/v1/agent/tools/list_simulation_runs/execute",
        json={
            "arguments": {"environment_id": study_a["env"].id, "status": "COMPLETED"}
        },
    )
    assert r3.status_code == 200
    assert r3.json()["result"]["total"] == 2

    # 4. compare_runs_baseline_delta (own vs cross-tenant IDOR)
    r4 = await auth_client.post(
        "/api/v1/agent/tools/compare_runs_baseline_delta/execute",
        json={
            "arguments": {
                "candidate_simulation_id": study_a["cand_sim"].id,
                "baseline_simulation_id": study_a["base_sim"].id,
            }
        },
    )
    assert r4.status_code == 200
    cmp = r4.json()["result"]
    assert cmp["found"] is True
    assert cmp["same_environment"] is True
    assert cmp["metrics"]["total_cost_eur"]["delta"] == pytest.approx(-60.0)
    assert cmp["metrics"]["total_cost_eur"]["improved"] is True
    assert cmp["scorecard"]["revenue_streams"]["streams_separated"] is True

    r4_idor = await auth_client.post(
        "/api/v1/agent/tools/compare_runs_baseline_delta/execute",
        json={
            "arguments": {
                "candidate_simulation_id": study_a["cand_sim"].id,
                "baseline_simulation_id": study_b["base_sim"].id,
            }
        },
    )
    assert r4_idor.status_code == 200
    assert r4_idor.json()["result"]["found"] is False

    # 5. list_study_references (scoped to workspace A only)
    r5 = await auth_client.post(
        "/api/v1/agent/tools/list_study_references/execute",
        json={"arguments": {"limit": 10}},
    )
    assert r5.status_code == 200
    refs = r5.json()["result"]
    assert refs["total_datasets"] == 1
    assert refs["total_references"] == 1
    assert refs["datasets"][0]["name"] == "TUe Campus Load Profile"
    assert refs["references"][0]["title"] == "TUe Campus Benchmark Paper"
