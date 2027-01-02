"""Seed demo data for agent experiment explanation feature.

Run with: python -m app.seed_agent_demo

Creates:
- Demo user + workspace
- Environment with buildings
- Completed experiment with results
- Agent conversation with messages, cards, plan, and run
- Explanation artifact with evidence blocks
"""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.agent import (
    AgentConversation,
    AgentEvent,
    AgentInput,
    AgentMessage,
    AgentPlan,
    AgentRun,
)
from app.models.building import Building
from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
    AlgorithmType,
    BuildingType,
    ExperimentStatus,
    ScenarioStrategy,
    SimulationScope,
    WorkspaceRole,
)
from app.models.environment import Environment
from app.models.experiment import Experiment
from app.models.experiment_schedule import ExperimentSchedule
from app.models.explanation_artifact import (
    ExplanationArtifact,
    ExplanationBlock,
)
from app.models.scenario import Scenario
from app.models.strategy import Strategy
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def seed_agent_demo() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async with Session() as db:
        # 1. Find or create demo user
        result = await db.execute(select(User).where(User.email == "demo@digires.eu"))
        user = result.scalar_one_or_none()
        if user is None:
            print("ERROR: demo@digires.eu not found. Run 'python -m app.seed' first.")
            return

        # 2. Find or create workspace
        ws_result = await db.execute(
            select(Workspace)
            .join(WorkspaceMember)
            .where(WorkspaceMember.user_id == user.id)
        )
        ws = ws_result.scalar_one_or_none()
        if ws is None:
            ws = Workspace(
                name="Demo Workspace",
                slug=f"demo-{uuid.uuid4().hex[:6]}",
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
            await db.flush()
            print(f"  Created workspace {ws.id}")

        # 3. Create environment with buildings
        env = Environment(
            name="Demo District",
            environment_type="BUILDING",
            country="NL",
            latitude=52.37,
            longitude=4.89,
            user_id=user.id,
        )
        db.add(env)
        await db.flush()
        print(f"  Created environment {env.id}")

        building = Building(
            environment_id=env.id,
            building_type=BuildingType.RESIDENTIAL,
            floor_area_m2=200.0,
            name="Main House",
        )
        db.add(building)
        await db.flush()

        scenario = Scenario(
            environment_id=env.id,
            name="Self-consumption scenario",
            strategy=ScenarioStrategy.SELF_CONSUMPTION,
        )
        db.add(scenario)
        await db.flush()

        strategy = Strategy(
            name="Demo Strategy",
            scenario_id=scenario.id,
            scope=SimulationScope.BUILDING,
            building_id=building.id,
            algorithm=AlgorithmType.RULE_BASED,
            parameters={},
        )
        db.add(strategy)
        await db.flush()

        # 4. Create completed experiment
        experiment = Experiment(
            name="Demo Forecast — Load Prediction",
            environment_id=env.id,
            engine_id="ezcross",
            service="forecasting",
            created_by=user.id,
            algorithm_ids=["tide"],
            kpi_ids=["rmse", "mae"],
            target_column="load_kw",
            forecast_horizon_days=1,
            status=ExperimentStatus.COMPLETED,
            results={
                "metrics": {
                    "rmse": 0.847,
                    "mae": 0.621,
                    "r2": 0.932,
                    "mape": 8.5,
                },
                "chartData": [
                    {
                        "t": f"{h:02d}:00",
                        "forecasted": 1.5 + (h % 6) * 0.3,
                        "actual": 1.6 + (h % 6) * 0.28,
                    }
                    for h in range(24)
                ],
                "rawOutput": json.dumps(
                    {
                        "model": "Innova TiDE Load",
                        "version": 3,
                        "steps": 96,
                        "resolution": "15min",
                    }
                ),
            },
        )
        db.add(experiment)
        await db.flush()
        print(f"  Created experiment {experiment.id}")

        # 5. Create agent conversation
        conv = AgentConversation(
            workspace_id=ws.id,
            owner_id=user.id,
            title="Demo: Forecasting experiment",
            state=AgentConversationState.COMPLETED,
        )
        db.add(conv)
        await db.flush()

        # Messages
        user_msg = AgentMessage(
            conversation_id=conv.id,
            role="user",
            message_type="text",
            content="Run a forecasting experiment for the demo district",
            entity_refs=[],
            citations=[],
        )
        db.add(user_msg)

        assistant_msg = AgentMessage(
            conversation_id=conv.id,
            role="assistant",
            message_type="text",
            content="I found 1 required field missing. Which algorithms should I use? Options: tide, lstm",
            entity_refs=[],
            citations=[],
        )
        db.add(assistant_msg)

        reply_msg = AgentMessage(
            conversation_id=conv.id,
            role="user",
            message_type="text",
            content="Use tide",
            entity_refs=[],
            citations=[],
        )
        db.add(reply_msg)

        plan_msg = AgentMessage(
            conversation_id=conv.id,
            role="assistant",
            message_type="text",
            content="I've created a plan. Click Run to start the experiment.",
            entity_refs=[],
            citations=[],
        )
        db.add(plan_msg)
        await db.flush()

        # Inputs
        db.add(
            AgentInput(
                conversation_id=conv.id,
                field="service",
                value="forecasting",
                status="confirmed",
            )
        )
        db.add(
            AgentInput(
                conversation_id=conv.id,
                field="environment_id",
                value=env.id,
                status="confirmed",
            )
        )
        db.add(
            AgentInput(
                conversation_id=conv.id,
                field="algorithm_ids",
                value=["tide"],
                status="confirmed",
            )
        )
        db.add(
            AgentInput(
                conversation_id=conv.id,
                field="kpi_ids",
                value=["rmse", "mae"],
                status="confirmed",
            )
        )
        await db.flush()

        # Plan
        plan_payload = {
            "service": "forecasting",
            "algorithm_ids": ["tide"],
            "kpi_ids": ["rmse", "mae"],
            "objective": "Forecast load for Demo District",
            "horizon_days": 1,
            "warnings": [],
        }
        content_hash = hashlib.sha256(
            json.dumps(plan_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

        plan = AgentPlan(
            conversation_id=conv.id,
            version=1,
            content_hash=content_hash,
            payload=plan_payload,
            state=AgentPlanState.APPROVED,
            approved_by=user.id,
            approved_at=datetime.now(UTC),
        )
        db.add(plan)
        await db.flush()

        # Run
        run = AgentRun(
            plan_id=plan.id,
            status=AgentRunState.COMPLETED,
            current_stage="completed",
            progress_pct=100,
            resource_refs={"experiment_id": experiment.id},
            idempotency_key=f"demo-run-{uuid.uuid4().hex[:8]}",
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
        )
        db.add(run)
        await db.flush()

        # Events
        db.add(
            AgentEvent(
                run_id=run.id,
                conversation_id=conv.id,
                sequence=1,
                event_type="message_delta",
                payload={"text": "Starting forecast experiment..."},
            )
        )
        db.add(
            AgentEvent(
                run_id=run.id,
                conversation_id=conv.id,
                sequence=2,
                event_type="specialist_running",
                payload={
                    "task_name": "env_validate",
                    "purpose": "Validate environment",
                },
            )
        )
        db.add(
            AgentEvent(
                run_id=run.id,
                conversation_id=conv.id,
                sequence=3,
                event_type="specialist_completed",
                payload={"task_name": "env_validate", "summary": "Environment valid"},
            )
        )
        db.add(
            AgentEvent(
                run_id=run.id,
                conversation_id=conv.id,
                sequence=4,
                event_type="experiment_created",
                payload={"experiment_id": experiment.id},
            )
        )
        db.add(
            AgentEvent(
                run_id=run.id,
                conversation_id=conv.id,
                sequence=5,
                event_type="completed",
                payload={"status": "completed"},
            )
        )
        await db.flush()

        # 6. Create explanation artifact
        artifact = ExplanationArtifact(
            experiment_id=experiment.id,
            workspace_id=ws.id,
            owner_id=user.id,
            version=1,
            workload="forecasting",
            target="load_kw",
            scope="global",
            provider="temporal_perturbation",
            method_version="1.0",
            status="ready",
            quality_summary={
                "faithfulness": {"value": 0.85, "direction": "higher_is_better"},
                "stability": {"value": 0.92, "direction": "higher_is_better"},
                "coverage": {"value": 0.78, "direction": "higher_is_better"},
            },
        )
        db.add(artifact)
        await db.flush()

        # Evidence blocks
        db.add(
            ExplanationBlock(
                artifact_id=artifact.id,
                block_id="driver_ranking",
                kind="driver_ranking",
                method="temporal_perturbation",
                method_version="1.0",
                target="load_kw",
                units="delta",
                scope="global",
                inline_payload={
                    "features": [
                        {"feature": "temperature_c", "importance": 0.42},
                        {"feature": "hour_of_day", "importance": 0.28},
                        {"feature": "day_of_week", "importance": 0.18},
                        {"feature": "is_holiday", "importance": 0.12},
                    ],
                },
                provenance={"mask_strategy": "zero", "sample_count": 200},
            )
        )

        db.add(
            ExplanationBlock(
                artifact_id=artifact.id,
                block_id="residuals",
                kind="residuals",
                method="temporal_perturbation",
                method_version="1.0",
                target="load_kw",
                units="kW",
                scope="global",
                inline_payload={
                    "description": "Forecast residuals across validation set",
                    "mean_abs_error": 0.621,
                    "max_error": 2.1,
                    "percentile_95": 1.8,
                },
            )
        )

        db.add(
            ExplanationBlock(
                artifact_id=artifact.id,
                block_id="uncertainty",
                kind="uncertainty",
                method="temporal_perturbation",
                method_version="1.0",
                target="load_kw",
                units="kW",
                scope="global",
                inline_payload={
                    "description": "Prediction interval coverage",
                    "p10_coverage": 0.75,
                    "p90_coverage": 0.81,
                    "mean_interval_width": 1.2,
                },
            )
        )

        # Feature × time attribution block for heatmap
        db.add(
            ExplanationBlock(
                artifact_id=artifact.id,
                block_id="feature_time_attribution",
                kind="feature_time_attribution",
                method="temporal_perturbation",
                method_version="1.0",
                target="load_kw",
                units="delta",
                scope="global",
                inline_payload={
                    "features": [
                        "temperature_c",
                        "hour_of_day",
                        "day_of_week",
                        "is_holiday",
                    ],
                    "timesteps": [
                        # 24 hours × 4 features (temperature, hour, day, holiday)
                        [0.12, 0.05, 0.03, 0.01],  # 00:00
                        [0.10, 0.04, 0.03, 0.01],  # 01:00
                        [0.08, 0.03, 0.02, 0.01],  # 02:00
                        [0.06, 0.02, 0.02, 0.01],  # 03:00
                        [0.05, 0.02, 0.02, 0.01],  # 04:00
                        [0.08, 0.03, 0.02, 0.01],  # 05:00
                        [0.15, 0.06, 0.04, 0.02],  # 06:00
                        [0.25, 0.10, 0.06, 0.03],  # 07:00
                        [0.35, 0.14, 0.08, 0.04],  # 08:00
                        [0.42, 0.17, 0.10, 0.05],  # 09:00
                        [0.40, 0.16, 0.09, 0.04],  # 10:00
                        [0.38, 0.15, 0.09, 0.04],  # 11:00
                        [0.35, 0.14, 0.08, 0.04],  # 12:00
                        [0.38, 0.15, 0.09, 0.04],  # 13:00
                        [0.42, 0.17, 0.10, 0.05],  # 14:00
                        [0.45, 0.18, 0.11, 0.05],  # 15:00
                        [0.48, 0.19, 0.12, 0.06],  # 16:00
                        [0.52, 0.21, 0.13, 0.06],  # 17:00 (peak)
                        [0.48, 0.19, 0.12, 0.06],  # 18:00
                        [0.42, 0.17, 0.10, 0.05],  # 19:00
                        [0.35, 0.14, 0.08, 0.04],  # 20:00
                        [0.28, 0.11, 0.07, 0.03],  # 21:00
                        [0.20, 0.08, 0.05, 0.02],  # 22:00
                        [0.15, 0.06, 0.04, 0.02],  # 23:00
                    ],
                },
                provenance={"mask_strategy": "zero", "sample_count": 200},
            )
        )

        # Example schedules — linked to the demo experiment so the UI has results to show
        from datetime import timedelta

        now = datetime.now(UTC)

        schedule1 = ExperimentSchedule(
            owner_id=user.id,
            name="Daily Load Forecast",
            template_config={
                "service": "forecasting",
                "engine_id": "ezcross",
                "environment_id": env.id,
                "algorithm_ids": ["tide"],
                "kpi_ids": ["rmse", "mae"],
                "target_column": "load_kw",
                "forecast_horizon_days": 1,
            },
            cron_expression="0 6 * * *",  # Every day at 6 AM
            enabled=True,
            last_run_experiment_id=experiment.id,
            next_run_at=now + timedelta(hours=8),  # Next run in 8h
        )
        db.add(schedule1)

        schedule2 = ExperimentSchedule(
            owner_id=user.id,
            name="Weekly Optimization",
            template_config={
                "service": "optimisation",
                "engine_id": "ezcross",
                "environment_id": env.id,
                "algorithm_ids": ["cplex"],
                "kpi_ids": ["total_cost_eur", "peak_reduction_pct"],
            },
            interval_seconds=604800,  # Every 7 days
            enabled=True,
            last_run_experiment_id=experiment.id,
            next_run_at=now + timedelta(days=3),
        )
        db.add(schedule2)

        schedule3 = ExperimentSchedule(
            owner_id=user.id,
            name="Monthly Backtest",
            template_config={
                "service": "forecasting",
                "engine_id": "ezcross",
                "environment_id": env.id,
                "algorithm_ids": ["tide", "lstm"],
                "kpi_ids": ["rmse", "mae", "r2"],
                "target_column": "load_kw",
                "forecast_horizon_days": 30,
            },
            cron_expression="0 0 1 * *",  # First day of month
            enabled=False,  # Disabled by default
            last_run_experiment_id=experiment.id,
            next_run_at=None,
        )
        db.add(schedule3)
        await db.flush()

        # Backfill history so the schedule card shows a real run-trend strip.
        # Create several historical forecast experiments linked to schedule1.
        for day_ago in range(6, 0, -1):
            hist = Experiment(
                name="Daily Load Forecast (auto)",
                environment_id=env.id,
                engine_id="ezcross",
                service="forecasting",
                created_by=user.id,
                algorithm_ids=["tide"],
                kpi_ids=["rmse", "mae"],
                target_column="load_kw",
                forecast_horizon_days=1,
                status=ExperimentStatus.COMPLETED
                if day_ago != 3
                else ExperimentStatus.FAILED,
                created_at=now - timedelta(days=day_ago),
                results={
                    "metrics": {
                        "rmse": round(0.80 + (day_ago % 3) * 0.03, 3),
                        "mae": round(0.58 + (day_ago % 3) * 0.02, 3),
                        "r2": round(0.90 + (day_ago % 2) * 0.02, 3),
                    },
                    "chartData": [],
                }
                if day_ago != 3
                else None,
                source_schedule_id=schedule1.id,
            )
            db.add(hist)
            await db.flush()

        # The main demo experiment is also produced by schedule1 → newest run.
        experiment.source_schedule_id = schedule1.id
        experiment.created_at = now - timedelta(days=0)

        # Point schedule1's last run at the demo experiment (most recent completed).
        schedule1.last_run_experiment_id = experiment.id

        await db.commit()
        print("\n✅ Demo data seeded!")
        print("   User: demo@digires.eu / demo1234")
        print(f"   Workspace: {ws.id}")
        print(f"   Environment: {env.id}")
        print(f"   Experiment: {experiment.id}")
        print(f"   Conversation: {conv.id}")
        print(f"   Plan: {plan.id} (approved, v1)")
        print(f"   Run: {run.id} (completed)")
        print(f"   Artifact: {artifact.id} (ready, v1)")
        print(
            "   Blocks: 4 (driver_ranking, residuals, uncertainty, feature_time_attribution)"
        )
        print("   Schedules: 3 (Daily forecast, Weekly optimization, Monthly backtest)")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_agent_demo())
