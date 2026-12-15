"""Integration tests for P14 Portfolio Roll-up and P10 Study Report APIs.

Covers:
- Unauthenticated 401 checks on both endpoints
- Cross-user / non-member workspace and environment IDOR 404 checks
- Multi-environment portfolio roll-up with real buildings, assets, simulations,
  experiments, baseline deltas, and MCDA scorecard ranking
- Honest None handling for environments with zero completed simulations
- Report generation in JSON, HTML (print-ready & escaped), and native XLSX
  (verifying ZIP magic header and openpyxl workbook parsing)
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import openpyxl
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.building import Building
from app.models.enums import (
    AlgorithmType,
    AssetType,
    BuildingType,
    Country,
    EnvironmentType,
    ExperimentStatus,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def _register_user(client: AsyncClient, email: str, name: str) -> tuple[str, int]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "testpassword123", "name": name},
    )
    assert resp.status_code == 201, resp.text
    token = str(resp.json()["access_token"])
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert me.status_code == 200, me.text
    return token, int(me.json()["id"])


@pytest.mark.asyncio
async def test_portfolio_and_reports_require_auth(client: AsyncClient) -> None:
    r1 = await client.get("/api/v1/portfolio/summary")
    assert r1.status_code == 401

    r2 = await client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "portfolio",
            "role_preset": "business",
            "format": "json",
        },
    )
    assert r2.status_code == 401


@pytest.mark.asyncio
async def test_portfolio_and_reports_enforce_idor_404(
    client: AsyncClient, db: AsyncSession
) -> None:
    token_a, user_a_id = await _register_user(client, "alice-p14@example.com", "Alice")
    token_b, _user_b_id = await _register_user(client, "bob-p14@example.com", "Bob")

    ws_a = Workspace(
        name="Alice Lab",
        slug="alice-lab-p14",
        owner_id=user_a_id,
    )
    db.add(ws_a)
    await db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=ws_a.id,
            user_id=user_a_id,
            role=WorkspaceRole.OWNER,
        )
    )

    env_a = Environment(
        name="Alice Secret Microgrid",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=user_a_id,
        workspace_id=ws_a.id,
    )
    db.add(env_a)
    await db.commit()

    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Bob cannot read Alice's workspace portfolio
    ws_resp = await client.get(
        f"/api/v1/portfolio/summary?workspace_id={ws_a.id}",
        headers=headers_b,
    )
    assert ws_resp.status_code == 404

    # Bob cannot generate a portfolio report for Alice's workspace
    port_rep_resp = await client.post(
        "/api/v1/reports/generate",
        headers=headers_b,
        json={
            "report_scope": "portfolio",
            "role_preset": "business",
            "format": "json",
            "workspace_id": ws_a.id,
        },
    )
    assert port_rep_resp.status_code == 404

    # Bob cannot generate an environment report for Alice's environment
    env_rep_resp = await client.post(
        "/api/v1/reports/generate",
        headers=headers_b,
        json={
            "report_scope": "environment",
            "role_preset": "research",
            "format": "html",
            "environment_id": env_a.id,
        },
    )
    assert env_rep_resp.status_code == 404

    # Alice CAN access her own workspace portfolio
    headers_a = {"Authorization": f"Bearer {token_a}"}
    ok_resp = await client.get(
        f"/api/v1/portfolio/summary?workspace_id={ws_a.id}",
        headers=headers_a,
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["workspace_name"] == "Alice Lab"


@pytest.mark.asyncio
async def test_portfolio_rollup_and_report_formats_end_to_end(
    auth_client: AsyncClient, db: AsyncSession
) -> None:
    user_res = await db.execute(select(User))
    user = user_res.scalars().first()
    assert user is not None

    ws = Workspace(
        name="TU/e Energy Hub",
        slug="tue-energy-hub-p14",
        owner_id=user.id,
    )
    db.add(ws)
    await db.flush()
    db.add(
        WorkspaceMember(
            workspace_id=ws.id,
            user_id=user.id,
            role=WorkspaceRole.OWNER,
        )
    )

    # Env 1: Benchmarked LEC with baseline RULE_BASED + optimized MILP
    env1 = Environment(
        name="Eindhoven Campus <LEC>",
        environment_type=EnvironmentType.LEC,
        country=Country.NL,
        user_id=user.id,
        workspace_id=ws.id,
    )
    # Env 2: Benchmarked Office with single RULE_BASED simulation (no baseline delta)
    env2 = Environment(
        name="Antwerp Logistics",
        environment_type=EnvironmentType.BUILDING,
        country=Country.BE,
        user_id=user.id,
        workspace_id=ws.id,
    )
    # Env 3: Draft site with ZERO simulations (must return None honestly, never fake 0s)
    env3 = Environment(
        name="Stockholm Draft",
        environment_type=EnvironmentType.BUILDING,
        country=Country.SE,
        user_id=user.id,
        workspace_id=ws.id,
    )
    db.add_all([env1, env2, env3])
    await db.flush()

    b1 = Building(
        name="Vertigo Hall",
        building_type=BuildingType.OFFICE,
        floor_area_m2=2400.0,
        environment_id=env1.id,
    )
    b2 = Building(
        name="Atlas Hall",
        building_type=BuildingType.OFFICE,
        floor_area_m2=3100.0,
        environment_id=env1.id,
    )
    b3 = Building(
        name="Depot North",
        building_type=BuildingType.WAREHOUSE,
        floor_area_m2=1800.0,
        environment_id=env2.id,
    )
    db.add_all([b1, b2, b3])
    await db.flush()

    db.add_all(
        [
            Asset(
                name="Campus PV South",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=150.0,
                efficiency=0.95,
                environment_id=env1.id,
                building_id=b1.id,
            ),
            Asset(
                name="Campus BESS",
                asset_type=AssetType.BATTERY,
                capacity_kw=100.0,
                storage_kwh=300.0,
                efficiency=0.92,
                environment_id=env1.id,
                building_id=b1.id,
            ),
            Asset(
                name="Depot PV",
                asset_type=AssetType.SOLAR_PV,
                capacity_kw=40.0,
                efficiency=0.94,
                environment_id=env2.id,
                building_id=b3.id,
            ),
        ]
    )

    db.add(
        Experiment(
            workspace_id=ws.id,
            environment_id=env1.id,
            created_by=user.id,
            name="MILP Sensitivity",
            engine_id="ezcross-milp",
            service="optimization",
            status=ExperimentStatus.COMPLETED,
        )
    )

    scen1 = Scenario(
        name="Baseline vs MILP",
        strategy=ScenarioStrategy.BALANCED,
        environment_id=env1.id,
    )
    scen2 = Scenario(
        name="Depot Default",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
        environment_id=env2.id,
    )
    db.add_all([scen1, scen2])
    await db.flush()

    strat1_rb = Strategy(
        name="Rule-Based Baseline",
        scenario_id=scen1.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
        parameters={"tariff": "dynamic"},
    )
    strat1_milp = Strategy(
        name="MILP Optimal",
        scenario_id=scen1.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.MILP,
        parameters={"solver": "highs", "horizon_hours": 24},
    )
    strat2_rb = Strategy(
        name="Depot RB",
        scenario_id=scen2.id,
        scope=SimulationScope.NETWORK,
        algorithm=AlgorithmType.RULE_BASED,
    )
    db.add_all([strat1_rb, strat1_milp, strat2_rb])
    await db.flush()

    now = datetime.now(UTC)
    sim1_base = Simulation(
        strategy_id=strat1_rb.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
        kpis={
            "total_cost_eur": 1200.0,
            "peak_import_kw": 85.0,
            "grid_import_kwh": 4000.0,
            "grid_export_kwh": 300.0,
            "self_sufficiency_pct": 42.0,
            "co2_emissions_kg": 1600.0,
        },
        solve_time_s=0.05,
        completed_at=now - timedelta(hours=2),
    )
    sim1_milp = Simulation(
        strategy_id=strat1_milp.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="MILP",
        horizon_hours=24,
        kpis={
            "total_cost_eur": 900.0,
            "peak_import_kw": 55.0,
            "grid_import_kwh": 2900.0,
            "grid_export_kwh": 450.0,
            "self_sufficiency_pct": 66.0,
            "co2_emissions_kg": 1100.0,
            "solve_time_s": 0.35,
        },
        dispatch=[
            {
                "hour": h,
                "demand_kw": 30.0,
                "pv_kw": 18.0 if 9 <= h <= 15 else 0.0,
                "grid_import_kw": 15.0,
                "grid_export_kw": 2.0,
                "battery_charge_kw": 4.0,
                "battery_discharge_kw": 3.0,
                "battery_soc": 50.0 + h,
            }
            for h in range(24)
        ],
        solve_time_s=0.35,
        completed_at=now - timedelta(hours=1),
    )
    sim2_rb = Simulation(
        strategy_id=strat2_rb.id,
        status=SimulationStatus.COMPLETED,
        algorithm_used="RULE_BASED",
        horizon_hours=24,
        kpis={
            "total_cost_eur": 1850.0,
            "peak_import_kw": 120.0,
            "self_sufficiency_pct": 20.0,
            "co2_emissions_kg": 2400.0,
        },
        solve_time_s=0.04,
        completed_at=now - timedelta(minutes=30),
    )
    db.add_all([sim1_base, sim1_milp, sim2_rb])
    await db.commit()

    # ── P14: Workspace Portfolio Roll-up ────────────────────────────────────
    port_resp = await auth_client.get(f"/api/v1/portfolio/summary?workspace_id={ws.id}")
    assert port_resp.status_code == 200, port_resp.text
    port = port_resp.json()

    assert port["workspace_id"] == ws.id
    assert port["workspace_name"] == "TU/e Energy Hub"
    assert port["environment_count"] == 3
    assert port["total_buildings"] == 3
    assert port["total_assets"] == 3
    assert port["total_pv_kwp"] == 190.0
    assert port["total_bess_kwh"] == 300.0
    assert port["fleet_total_cost_eur"] == 2750.0
    assert port["fleet_cost_savings_eur"] == 300.0
    assert port["avg_self_sufficiency_pct"] == 43.0
    assert port["fleet_co2_kg"] == 3500.0

    # MCDA Scorecard synthesis ranks env1 (#1) ahead of env2 (#2)
    assert port["scorecard"] is not None
    assert port["scorecard"]["benchmarked_count"] == 2
    assert port["scorecard"]["best_environment_id"] == env1.id

    rows_by_id = {r["environment_id"]: r for r in port["environments"]}
    assert rows_by_id[env1.id]["rank"] == 1
    assert rows_by_id[env1.id]["cost_savings_eur"] == 300.0
    assert rows_by_id[env1.id]["cost_savings_pct"] == 25.0
    assert rows_by_id[env1.id]["experiment_count"] == 1
    assert rows_by_id[env2.id]["rank"] == 2
    assert rows_by_id[env2.id]["baseline_cost_eur"] is None

    # Env 3 has ZERO simulations -> strictly None, never invented numbers
    assert rows_by_id[env3.id]["latest_simulation_id"] is None
    assert rows_by_id[env3.id]["total_cost_eur"] is None
    assert rows_by_id[env3.id]["rank"] is None
    assert rows_by_id[env3.id]["scorecard_composite_score"] is None

    # ── P10: Environment Study Reports (JSON, HTML, XLSX) ───────────────────
    json_resp = await auth_client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "environment",
            "role_preset": "research",
            "format": "json",
            "environment_id": env1.id,
            "baseline_simulation_id": sim1_base.id,
            "candidate_simulation_id": sim1_milp.id,
        },
    )
    assert json_resp.status_code == 200, json_resp.text
    report_json = json_resp.json()
    assert report_json["report_scope"] == "environment"
    assert report_json["role_preset"] == "research"
    assert report_json["provenance"]["candidate_simulation_id"] == sim1_milp.id
    assert report_json["provenance"]["baseline_simulation_id"] == sim1_base.id
    assert report_json["dispatch_summary"]["steps_count"] == 24
    cost_kpi = next(
        r for r in report_json["kpi_comparison"] if r["metric"] == "total_cost_eur"
    )
    assert cost_kpi["baseline"] == 1200.0
    assert cost_kpi["candidate"] == 900.0
    assert cost_kpi["delta"] == -300.0

    # Cross-environment simulation ID must be rejected with 404 (IDOR-safe)
    cross_sim_resp = await auth_client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "environment",
            "role_preset": "business",
            "format": "json",
            "environment_id": env1.id,
            "candidate_simulation_id": sim2_rb.id,
        },
    )
    assert cross_sim_resp.status_code == 404

    # HTML format (escaped `<LEC>` and print-ready CSS)
    html_resp = await auth_client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "environment",
            "role_preset": "business",
            "format": "html",
            "environment_id": env1.id,
        },
    )
    assert html_resp.status_code == 200
    assert html_resp.headers["content-type"].startswith("text/html")
    assert "attachment; filename=" in html_resp.headers["content-disposition"]
    assert "&lt;LEC&gt;" in html_resp.text
    assert "<LEC>" not in html_resp.text
    assert "@media print" in html_resp.text

    # XLSX format (binary ZIP header + parseable by openpyxl)
    xlsx_resp = await auth_client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "environment",
            "role_preset": "research",
            "format": "xlsx",
            "environment_id": env1.id,
        },
    )
    assert xlsx_resp.status_code == 200
    assert (
        xlsx_resp.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert xlsx_resp.content[:4] == b"PK\x03\x04"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
    assert "Summary" in wb.sheetnames
    assert "KPI_Comparison" in wb.sheetnames
    assert "Assets_Fleet" in wb.sheetnames
    assert "Dispatch_Sample" in wb.sheetnames

    # Portfolio XLSX export
    port_xlsx = await auth_client.post(
        "/api/v1/reports/generate",
        json={
            "report_scope": "portfolio",
            "role_preset": "business",
            "format": "xlsx",
            "workspace_id": ws.id,
        },
    )
    assert port_xlsx.status_code == 200
    assert port_xlsx.content[:4] == b"PK\x03\x04"
    wb_port = openpyxl.load_workbook(io.BytesIO(port_xlsx.content))
    assert "Portfolio_Benchmark" in wb_port.sheetnames
