"""DB integration tests for P5 baseline-delta/imbalance & P12 grid-limit API endpoints."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.building import Building
from app.models.enums import (
    AlgorithmType,
    BuildingType,
    ScenarioStrategy,
    SimulationScope,
    SimulationStatus,
)
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.models.user import User


async def _create_owned_simulation(
    db: AsyncSession,
    *,
    user: User,
    algorithm_used: str,
    status: SimulationStatus = SimulationStatus.COMPLETED,
    kpis: dict[str, Any] | None = None,
    dispatch: list[dict[str, Any]] | None = None,
    env: Environment | None = None,
) -> tuple[Environment, Simulation]:
    if env is None:
        env = Environment(
            name=f"P5 Env {uuid.uuid4().hex[:6]}",
            environment_type="BUILDING",
            country="NL",
            latitude=52.37,
            longitude=4.89,
            user_id=user.id,
        )
        db.add(env)
        await db.flush()

    building = Building(
        environment_id=env.id,
        building_type=BuildingType.RESIDENTIAL,
        floor_area_m2=180.0,
        name="Test Building",
    )
    db.add(building)
    await db.flush()

    scenario = Scenario(
        environment_id=env.id,
        name=f"Scenario {uuid.uuid4().hex[:6]}",
        strategy=ScenarioStrategy.SELF_CONSUMPTION,
    )
    db.add(scenario)
    await db.flush()

    strategy = Strategy(
        name=f"Strategy {algorithm_used}",
        scenario_id=scenario.id,
        scope=SimulationScope.BUILDING,
        building_id=building.id,
        algorithm=AlgorithmType.RULE_BASED,
    )
    db.add(strategy)
    await db.flush()

    sim = Simulation(
        strategy_id=strategy.id,
        status=status,
        algorithm_used=algorithm_used,
        horizon_hours=4,
        solve_time_s=0.15,
        kpis=kpis,
        dispatch=dispatch,
        forecast_data={"demand": [10.0, 10.0, 10.0, 10.0], "pv": [0.0, 4.0, 6.0, 0.0]},
    )
    db.add(sim)
    await db.commit()
    await db.refresh(sim)
    return env, sim


class TestBaselineDeltaAndImbalanceAPI:
    @pytest.mark.asyncio
    async def test_unauthenticated_requests_return_401(
        self, client: AsyncClient
    ) -> None:
        resp1 = await client.post(
            "/api/v1/kpi/baseline-delta",
            json={"baseline_simulation_id": 1, "candidate_simulation_id": 2},
        )
        assert resp1.status_code == 401

        resp2 = await client.post(
            "/api/v1/kpi/schedule-imbalance",
            json={
                "committed_schedule_kw": [10.0, 10.0],
                "actual_net_grid_kw": [11.0, 9.0],
            },
        )
        assert resp2.status_code == 401

    @pytest.mark.asyncio
    async def test_baseline_delta_happy_path_with_real_simulations(
        self,
        db: AsyncSession,
        auth_client: AsyncClient,
    ) -> None:
        user_email = getattr(auth_client, "_test_user_email")
        user = (
            await db.execute(select(User).where(User.email == user_email))
        ).scalar_one()

        baseline_dispatch = [
            {
                "hour": h,
                "pv_kw": pv,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": imp,
                "grid_export_kw": exp,
                "battery_soc": 0.0,
            }
            for h, (pv, imp, exp) in enumerate(
                [(0.0, 10.0, 0.0), (4.0, 6.0, 0.0), (6.0, 4.0, 0.0), (0.0, 10.0, 0.0)]
            )
        ]
        candidate_dispatch = [
            {
                "hour": h,
                "pv_kw": pv,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": imp,
                "grid_export_kw": exp,
                "battery_soc": 0.0,
            }
            for h, (pv, imp, exp) in enumerate(
                [(0.0, 12.0, 0.0), (4.0, 4.0, 0.0), (6.0, 4.0, 0.0), (0.0, 8.0, 0.0)]
            )
        ]

        env, baseline_sim = await _create_owned_simulation(
            db,
            user=user,
            algorithm_used="rule_based",
            kpis={
                "total_cost_eur": 75.0,
                "peak_import_kw": 10.0,
                "grid_import_kwh": 30.0,
                "grid_export_kwh": 0.0,
                "self_sufficiency_pct": 25.0,
                "self_consumption_pct": 100.0,
                "co2_emissions_kg": 11.67,
            },
            dispatch=baseline_dispatch,
        )
        _, candidate_sim = await _create_owned_simulation(
            db,
            user=user,
            env=env,
            algorithm_used="milp",
            kpis={
                "total_cost_eur": 60.0,
                "peak_import_kw": 8.0,
                "grid_import_kwh": 28.0,
                "grid_export_kwh": 0.0,
                "self_sufficiency_pct": 30.0,
                "self_consumption_pct": 100.0,
                "co2_emissions_kg": 10.89,
            },
            dispatch=candidate_dispatch,
        )

        resp = await auth_client.post(
            "/api/v1/kpi/baseline-delta",
            json={
                "baseline_simulation_id": baseline_sim.id,
                "candidate_simulation_id": candidate_sim.id,
                "imbalance_short_price_eur_mwh": 120.0,
                "imbalance_long_price_eur_mwh": 40.0,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["baseline_simulation_id"] == baseline_sim.id
        assert data["candidate_simulation_id"] == candidate_sim.id
        assert data["baseline_algorithm"] == "rule_based"
        assert data["candidate_algorithm"] == "milp"
        assert data["summary"]["cost_savings_eur"] == pytest.approx(15.0)
        assert data["summary"]["cost_savings_pct"] == pytest.approx(20.0)
        assert data["summary"]["peak_reduction_kw"] == pytest.approx(2.0)
        assert data["metrics"]["co2_kg"]["delta_abs"] == pytest.approx(-0.78)
        assert data["imbalance"] is not None
        # Deviations: [+2, -2, 0, -2] => pos=2 kWh, neg=4 kWh, cost=0.24, rev=0.16, net=0.08
        assert data["imbalance"]["positive_imbalance_kwh"] == pytest.approx(2.0)
        assert data["imbalance"]["negative_imbalance_kwh"] == pytest.approx(4.0)
        assert data["imbalance"]["net_imbalance_settlement_eur"] == pytest.approx(0.08)

    @pytest.mark.asyncio
    async def test_idor_blocks_access_to_other_users_simulation(
        self,
        db: AsyncSession,
        auth_client: AsyncClient,
    ) -> None:
        user_email = getattr(auth_client, "_test_user_email")
        user_a = (
            await db.execute(select(User).where(User.email == user_email))
        ).scalar_one()

        user_b = User(
            email=f"other-{uuid.uuid4().hex[:8]}@example.com",
            password_hash="not-a-real-login-hash",
            name="Other User",
        )
        db.add(user_b)
        await db.commit()
        await db.refresh(user_b)

        _, sim_a = await _create_owned_simulation(
            db, user=user_a, algorithm_used="rule_based", kpis={"total_cost_eur": 50.0}
        )
        _, sim_b = await _create_owned_simulation(
            db, user=user_b, algorithm_used="milp", kpis={"total_cost_eur": 40.0}
        )

        # User A attempts to compare against User B's simulation -> must return 404
        resp = await auth_client.post(
            "/api/v1/kpi/baseline-delta",
            json={
                "baseline_simulation_id": sim_a.id,
                "candidate_simulation_id": sim_b.id,
            },
        )
        assert resp.status_code == 404

    @pytest.mark.asyncio
    async def test_schedule_imbalance_endpoint(
        self,
        auth_client: AsyncClient,
    ) -> None:
        resp = await auth_client.post(
            "/api/v1/kpi/schedule-imbalance",
            json={
                "committed_schedule_kw": [10.0, 10.0, 10.0, 10.0],
                "actual_net_grid_kw": [12.0, 8.0, 10.0, 10.0],
                "imbalance_short_price_eur_mwh": 120.0,
                "imbalance_long_price_eur_mwh": 40.0,
                "timestep_minutes": 60.0,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["horizon_steps"] == 4
        assert body["positive_imbalance_kwh"] == pytest.approx(2.0)
        assert body["negative_imbalance_kwh"] == pytest.approx(2.0)
        assert body["imbalance_cost_eur"] == pytest.approx(0.24)
        assert body["imbalance_revenue_eur"] == pytest.approx(0.08)
        assert body["net_imbalance_settlement_eur"] == pytest.approx(0.16)
        assert body["schedule_adherence_pct"] == pytest.approx(90.0)

        bad_resp = await auth_client.post(
            "/api/v1/kpi/schedule-imbalance",
            json={
                "committed_schedule_kw": [10.0, 10.0],
                "actual_net_grid_kw": [12.0],
            },
        )
        assert bad_resp.status_code == 422

    @pytest.mark.asyncio
    async def test_algorithm_comparison_run_enforces_zero_export_hours(
        self,
        db: AsyncSession,
        auth_client: AsyncClient,
    ) -> None:
        user_email = getattr(auth_client, "_test_user_email")
        user = (
            await db.execute(select(User).where(User.email == user_email))
        ).scalar_one()
        env = Environment(
            name="P12 Grid Env",
            environment_type="BUILDING",
            country="NL",
            latitude=52.37,
            longitude=4.89,
            user_id=user.id,
        )
        db.add(env)
        await db.commit()
        await db.refresh(env)

        resp = await auth_client.post(
            "/api/v1/algorithm-comparison/run",
            json={
                "algorithm_names": ["rule_based", "milp", "mpc"],
                "environment_id": env.id,
                "horizon_hours": 6,
                "pv_forecast_p50": [0.0, 12.0, 18.0, 18.0, 10.0, 0.0],
                "demand_forecast": [4.0, 3.0, 3.0, 3.0, 4.0, 8.0],
                "grid_limit_kw": 25.0,
                "zero_export_hours": [2, 3],
                "battery_capacity_kw": 5.0,
                "battery_capacity_kwh": 10.0,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["algorithms"]) == 3
        for algo in body["algorithms"]:
            assert algo["status"] == "optimal"
            assert algo["grid_limit_breach_steps"] == 0
            assert algo["zero_export_window_steps"] == 2
