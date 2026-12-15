"""Unit and PostgreSQL integration tests for agent study-archive tools."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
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
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.lec import LEC
from app.models.reference import Reference
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.services.agent import orchestrator
from app.services.agent.contracts import ToolCallProposed
from app.services.agent.tool_registry import (
    PROFILE_TOOL_POLICY,
    TOOL_DEFINITIONS,
    is_tool_allowed,
    snapshot_definitions,
)
from app.services.agent.tools.study_archive import (
    STUDY_ARCHIVE_TOOLS,
    execute_study_archive_tool,
)


async def _seed_user_with_workspace(
    db: AsyncSession, *, email: str, name: str, slug: str
) -> tuple[User, Workspace]:
    user = User(
        email=email,
        password_hash=hash_password("testpassword123"),
        name=name,
    )
    db.add(user)
    await db.flush()

    workspace = Workspace(name=f"{name} Workspace", slug=slug, owner_id=user.id)
    db.add(workspace)
    await db.flush()

    db.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user.id,
            role=WorkspaceRole.OWNER,
        )
    )
    await db.flush()
    return user, workspace


async def _seed_study_fixture(
    db: AsyncSession,
    *,
    user: User,
    workspace: Workspace,
    env_name: str,
    country: Country = Country.NL,
) -> dict[str, Any]:
    env = Environment(
        name=env_name,
        description=f"Site for {env_name}",
        environment_type=EnvironmentType.LEC,
        status=EnvironmentStatus.PUBLISHED,
        country=country,
        latitude=51.4416,
        longitude=5.4697,
        user_id=user.id,
        workspace_id=workspace.id,
    )
    db.add(env)
    await db.flush()

    lec = LEC(
        name=f"{env_name} LEC",
        transformer_capacity_kw=400.0,
        environment_id=env.id,
    )
    db.add(lec)
    await db.flush()

    b1 = Building(
        name="Residential Block A",
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=1200.0,
        is_energy_hub=True,
        environment_id=env.id,
        lec_id=lec.id,
    )
    b2 = Building(
        name="Office Block B",
        building_type=BuildingType.OFFICE,
        floor_area_m2=800.0,
        is_energy_hub=False,
        environment_id=env.id,
        lec_id=lec.id,
    )
    db.add_all([b1, b2])
    await db.flush()

    pv = Asset(
        name="Rooftop PV",
        asset_type=AssetType.SOLAR_PV,
        capacity_kw=120.0,
        efficiency=0.96,
        environment_id=env.id,
        building_id=b1.id,
    )
    bess = Asset(
        name="Community BESS",
        asset_type=AssetType.BATTERY,
        capacity_kw=60.0,
        storage_kwh=180.0,
        efficiency=0.92,
        environment_id=env.id,
        building_id=b1.id,
    )
    db.add_all([pv, bess])
    await db.flush()

    scenario = Scenario(
        name="Baseline Scenario",
        strategy=ScenarioStrategy.BALANCED,
        environment_id=env.id,
    )
    db.add(scenario)
    await db.flush()

    base_strategy = Strategy(
        name="Rule-Based Baseline",
        scenario_id=scenario.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
    )
    cand_strategy = Strategy(
        name="MILP Optimizer",
        scenario_id=scenario.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
    )
    db.add_all([base_strategy, cand_strategy])
    await db.flush()

    now = datetime.now(UTC)
    base_sim = Simulation(
        strategy_id=base_strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
        solve_time_s=0.12,
        completed_at=now,
        kpis={
            "total_cost_eur": 500.0,
            "grid_import_kwh": 2000.0,
            "grid_export_kwh": 400.0,
            "self_consumption_pct": 60.0,
            "self_sufficiency_pct": 50.0,
            "peak_import_kw": 100.0,
            "co2_kg": 500.0,
        },
    )
    cand_sim = Simulation(
        strategy_id=cand_strategy.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="MILP",
        horizon_hours=24,
        solve_time_s=0.45,
        completed_at=now,
        kpis={
            "total_cost_eur": 410.0,
            "grid_import_kwh": 1700.0,
            "grid_export_kwh": 250.0,
            "self_consumption_pct": 72.0,
            "self_sufficiency_pct": 62.5,
            "peak_import_kw": 80.0,
            "co2_kg": 420.0,
        },
    )
    no_kpi_sim = Simulation(
        strategy_id=cand_strategy.id,
        status=SimulationStatus.FAILED,
        algorithm_used="MILP",
        horizon_hours=24,
        kpis=None,
    )
    db.add_all([base_sim, cand_sim, no_kpi_sim])
    await db.flush()

    return {
        "env": env,
        "lec": lec,
        "buildings": [b1, b2],
        "assets": [pv, bess],
        "base_sim": base_sim,
        "cand_sim": cand_sim,
        "no_kpi_sim": no_kpi_sim,
    }


class TestToolRegistryStudyArchive:
    def test_all_five_study_archive_tools_registered_as_auto_read(self) -> None:
        defs = snapshot_definitions()
        assert len(defs) == 8
        assert set(defs.keys()) == set(TOOL_DEFINITIONS.keys())
        for name in STUDY_ARCHIVE_TOOLS:
            assert name in defs
            defn = defs[name]
            assert defn.authorization == "auto_read"
            assert defn.profiles == frozenset(
                {"lead", "planner", "evidence_summarizer"}
            )
            assert defn.input_schema.get("additionalProperties") is False
            assert is_tool_allowed(name, "lead")
            assert is_tool_allowed(name, "planner")
            assert is_tool_allowed(name, "evidence_summarizer")
            assert not is_tool_allowed(name, "specialist")
        assert PROFILE_TOOL_POLICY["specialist"] == frozenset()


class TestStudyArchiveToolsExecution:
    @pytest.mark.asyncio
    async def test_list_and_summary_enforce_owner_isolation(
        self, db: AsyncSession
    ) -> None:
        user_a, ws_a = await _seed_user_with_workspace(
            db, email="owner-a@example.com", name="Owner A", slug="ws-owner-a"
        )
        user_b, ws_b = await _seed_user_with_workspace(
            db, email="owner-b@example.com", name="Owner B", slug="ws-owner-b"
        )
        data_a = await _seed_study_fixture(
            db,
            user=user_a,
            workspace=ws_a,
            env_name="Eindhoven Hub",
            country=Country.NL,
        )
        data_b = await _seed_study_fixture(
            db,
            user=user_b,
            workspace=ws_b,
            env_name="Stockholm Site",
            country=Country.SE,
        )
        await db.commit()

        # User A lists environments -> only sees Eindhoven Hub
        listed = await execute_study_archive_tool(
            db,
            tool_name="list_environments",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={},
        )
        assert listed["total"] == 1
        assert len(listed["environments"]) == 1
        env_row = listed["environments"][0]
        assert env_row["id"] == data_a["env"].id
        assert env_row["name"] == "Eindhoven Hub"
        assert env_row["country"] == "NL"
        assert env_row["building_count"] == 2
        assert env_row["asset_count"] == 2
        assert env_row["simulation_count"] == 3
        assert env_row["latest_simulation_status"] in {"COMPLETED", "FAILED"}

        # Country filter works and rejects unknown countries cleanly
        nl_listed = await execute_study_archive_tool(
            db,
            tool_name="list_environments",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"country": "nl"},
        )
        assert nl_listed["total"] == 1

        se_listed = await execute_study_archive_tool(
            db,
            tool_name="list_environments",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"country": "SE"},
        )
        assert se_listed == {"environments": [], "total": 0}

        unknown_country = await execute_study_archive_tool(
            db,
            tool_name="list_environments",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"country": "XX"},
        )
        assert unknown_country == {"environments": [], "total": 0}

        # Own summary returns accurate totals
        summary = await execute_study_archive_tool(
            db,
            tool_name="get_environment_summary",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"environment_id": data_a["env"].id},
        )
        assert summary["found"] is True
        assert summary["environment"]["name"] == "Eindhoven Hub"
        assert len(summary["buildings"]) == 2
        assert len(summary["assets"]) == 2
        assert len(summary["lecs"]) == 1
        assert summary["totals"] == {
            "building_count": 2,
            "total_floor_area_m2": 2000.0,
            "asset_count": 2,
            "total_pv_kw": 120.0,
            "total_bess_kwh": 180.0,
            "total_bess_kw": 60.0,
        }

        # IDOR check: User A requesting User B's environment returns found=False
        foreign_summary = await execute_study_archive_tool(
            db,
            tool_name="get_environment_summary",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"environment_id": data_b["env"].id},
        )
        assert foreign_summary["found"] is False
        assert foreign_summary["environment"] is None
        assert foreign_summary["buildings"] == []
        assert foreign_summary["assets"] == []
        assert foreign_summary["lecs"] == []

    @pytest.mark.asyncio
    async def test_list_runs_and_compare_baseline_delta(self, db: AsyncSession) -> None:
        user_a, ws_a = await _seed_user_with_workspace(
            db, email="runs-a@example.com", name="Runs A", slug="ws-runs-a"
        )
        user_b, ws_b = await _seed_user_with_workspace(
            db, email="runs-b@example.com", name="Runs B", slug="ws-runs-b"
        )
        data_a = await _seed_study_fixture(
            db, user=user_a, workspace=ws_a, env_name="District Alpha"
        )
        data_b = await _seed_study_fixture(
            db, user=user_b, workspace=ws_b, env_name="District Beta"
        )
        await db.commit()

        # Filter by status and algorithm
        completed = await execute_study_archive_tool(
            db,
            tool_name="list_simulation_runs",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"status": "COMPLETED", "algorithm": "MILP"},
        )
        assert completed["total"] == 1
        assert completed["simulations"][0]["id"] == data_a["cand_sim"].id
        assert completed["simulations"][0]["environment_name"] == "District Alpha"

        # Foreign environment filter yields empty result (no leakage)
        foreign_runs = await execute_study_archive_tool(
            db,
            tool_name="list_simulation_runs",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"environment_id": data_b["env"].id},
        )
        assert foreign_runs == {"simulations": [], "total": 0}

        # Baseline-delta comparison
        cmp = await execute_study_archive_tool(
            db,
            tool_name="compare_runs_baseline_delta",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={
                "candidate_simulation_id": data_a["cand_sim"].id,
                "baseline_simulation_id": data_a["base_sim"].id,
            },
        )
        assert cmp["found"] is True
        assert cmp["same_environment"] is True
        assert cmp["candidate"]["id"] == data_a["cand_sim"].id
        assert cmp["baseline"]["id"] == data_a["base_sim"].id

        cost = cmp["metrics"]["total_cost_eur"]
        assert cost["candidate"] == pytest.approx(410.0)
        assert cost["baseline"] == pytest.approx(500.0)
        assert cost["delta"] == pytest.approx(-90.0)
        assert cost["delta_pct"] == pytest.approx(-18.0)
        assert cost["direction"] == "lower_is_better"
        assert cost["improved"] is True

        sc = cmp["metrics"]["self_consumption_pct"]
        assert sc["delta"] == pytest.approx(12.0)
        assert sc["delta_pct"] == pytest.approx(20.0)
        assert sc["direction"] == "higher_is_better"
        assert sc["improved"] is True

        assert cmp["scorecard"]["revenue_streams"]["streams_separated"] is True
        assert cmp["scorecard"]["objectives"]["peak_demand_delta_pct"]["met"] is True
        assert cmp["scorecard"]["objectives"]["grid_import_delta_pct"]["met"] is True
        assert cmp["scorecard"]["objectives"]["co2_delta_pct"]["met"] is True

        # Missing KPIs -> structured found=False (zero fabricated KPIs)
        missing_kpi = await execute_study_archive_tool(
            db,
            tool_name="compare_runs_baseline_delta",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={
                "candidate_simulation_id": data_a["no_kpi_sim"].id,
                "baseline_simulation_id": data_a["base_sim"].id,
            },
        )
        assert missing_kpi["found"] is False
        assert "KPI" in missing_kpi["reason"]

        # IDOR check: comparing against foreign user's simulation returns found=False
        idor_cmp = await execute_study_archive_tool(
            db,
            tool_name="compare_runs_baseline_delta",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={
                "candidate_simulation_id": data_a["cand_sim"].id,
                "baseline_simulation_id": data_b["base_sim"].id,
            },
        )
        assert idor_cmp["found"] is False

    @pytest.mark.asyncio
    async def test_compare_handles_zero_baseline_without_zero_division(
        self, db: AsyncSession
    ) -> None:
        user, ws = await _seed_user_with_workspace(
            db, email="zero-base@example.com", name="Zero Base", slug="ws-zero-base"
        )
        data = await _seed_study_fixture(
            db, user=user, workspace=ws, env_name="Zero Base Env"
        )
        data["base_sim"].kpis = {
            "total_cost_eur": 0.0,
            "grid_import_kwh": 0.0,
            "self_consumption_pct": 50.0,
        }
        data["cand_sim"].kpis = {
            "total_cost_eur": 10.0,
            "grid_import_kwh": 0.0,
            "self_consumption_pct": 50.0,
        }
        await db.commit()

        cmp = await execute_study_archive_tool(
            db,
            tool_name="compare_runs_baseline_delta",
            user_id=user.id,
            workspace_id=ws.id,
            arguments={
                "candidate_simulation_id": data["cand_sim"].id,
                "baseline_simulation_id": data["base_sim"].id,
            },
        )
        assert cmp["found"] is True
        assert cmp["metrics"]["total_cost_eur"]["delta_pct"] is None
        assert cmp["metrics"]["total_cost_eur"]["improved"] is False
        assert cmp["metrics"]["self_consumption_pct"]["delta"] == 0.0
        assert cmp["metrics"]["self_consumption_pct"]["improved"] is None

    @pytest.mark.asyncio
    async def test_list_study_references_workspace_scoped_and_searchable(
        self, db: AsyncSession
    ) -> None:
        user_a, ws_a = await _seed_user_with_workspace(
            db, email="refs-a@example.com", name="Refs A", slug="ws-refs-a"
        )
        user_b, ws_b = await _seed_user_with_workspace(
            db, email="refs-b@example.com", name="Refs B", slug="ws-refs-b"
        )
        db.add_all(
            [
                Dataset(
                    workspace_id=ws_a.id,
                    name="Eindhoven PV 2025",
                    description="15-min solar irradiance",
                    file_type=FileType.CSV,
                    category=DatasetCategory.PV,
                    file_path="/data/pv_2025.csv",
                    file_size_bytes=1024,
                    row_count=35040,
                    uploaded_by=user_a.id,
                ),
                Dataset(
                    workspace_id=ws_b.id,
                    name="Secret Foreign Dataset",
                    description="Should never leak",
                    file_type=FileType.CSV,
                    category=DatasetCategory.DEMAND,
                    file_path="/data/secret.csv",
                    file_size_bytes=512,
                    row_count=8760,
                    uploaded_by=user_b.id,
                ),
                Reference(
                    workspace_id=ws_a.id,
                    title="EU RED III Energy Sharing Study",
                    ref_type=ReferenceType.PAPER,
                    authors="J. Doe et al.",
                    year=2025,
                    doi="10.1000/red3",
                    created_by=user_a.id,
                ),
                Reference(
                    workspace_id=ws_b.id,
                    title="Private Foreign Report",
                    ref_type=ReferenceType.REPORT,
                    authors="Other Author",
                    year=2024,
                    created_by=user_b.id,
                ),
            ]
        )
        await db.commit()

        res = await execute_study_archive_tool(
            db,
            tool_name="list_study_references",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={},
        )
        assert res["total_datasets"] == 1
        assert res["total_references"] == 1
        assert res["datasets"][0]["name"] == "Eindhoven PV 2025"
        assert res["references"][0]["title"] == "EU RED III Energy Sharing Study"

        # Query filter
        filtered = await execute_study_archive_tool(
            db,
            tool_name="list_study_references",
            user_id=user_a.id,
            workspace_id=ws_a.id,
            arguments={"query": "RED III"},
        )
        assert filtered["total_datasets"] == 0
        assert filtered["total_references"] == 1

    @pytest.mark.asyncio
    async def test_limit_validation_and_orchestrator_dispatch(
        self, db: AsyncSession
    ) -> None:
        user, ws = await _seed_user_with_workspace(
            db, email="orch@example.com", name="Orch User", slug="ws-orch"
        )
        await _seed_study_fixture(
            db, user=user, workspace=ws, env_name="Orchestrator Site"
        )
        await db.commit()

        with pytest.raises(ValueError, match="limit"):
            await execute_study_archive_tool(
                db,
                tool_name="list_environments",
                user_id=user.id,
                workspace_id=ws.id,
                arguments={"limit": 0},
            )
        with pytest.raises(ValueError, match="limit"):
            await execute_study_archive_tool(
                db,
                tool_name="list_environments",
                user_id=user.id,
                workspace_id=ws.id,
                arguments={"limit": 51},
            )

        with patch.object(
            orchestrator, "append_event", new_callable=AsyncMock
        ) as mock_append:
            await orchestrator._execute_tool(
                db,
                ToolCallProposed(
                    call_id="c-archive",
                    name="list_environments",
                    arguments={"limit": 10},
                ),
                run_id=1,
                conversation_id=2,
                user_id=user.id,
                workspace_id=ws.id,
            )
            exec_events = [
                c.args[4]
                for c in mock_append.call_args_list
                if c.args[3] == "tool_exec"
            ]
            assert len(exec_events) == 1
            assert exec_events[0]["success"] is True
            assert exec_events[0]["result"]["total"] == 1
            assert (
                exec_events[0]["result"]["environments"][0]["name"]
                == "Orchestrator Site"
            )
