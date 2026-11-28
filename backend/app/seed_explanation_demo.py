"""Link explanation artifact + agent demo to the real TiDE forecast experiment.

Creates an explanation artifact (with blocks) and an agent conversation/plan/run
that all reference experiment 910 (TiDE Load Forecast — 7-day horizon), so the
Explanation Lab and agent shell both work against real chart data.

Run with: python -m app.seed_explanation_demo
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
from app.models.enums import (
    AgentConversationState,
    AgentPlanState,
    AgentRunState,
)
from app.models.experiment import Experiment
from app.models.explanation_artifact import ExplanationArtifact, ExplanationBlock
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember


async def seed_explanation_demo() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async with Session() as db:
        # 1. Find demo user
        result = await db.execute(select(User).where(User.email == "demo@digires.eu"))
        user = result.scalar_one_or_none()
        if user is None:
            print("ERROR: demo@digires.eu not found. Run 'app.seed' first.")
            return

        # 2. Find workspace
        ws_result = await db.execute(
            select(Workspace)
            .join(WorkspaceMember)
            .where(WorkspaceMember.user_id == user.id)
        )
        ws = ws_result.scalar_one_or_none()

        # 3. Find all forecasting experiments
        exp_result = await db.execute(
            select(Experiment)
            .where(Experiment.service == "forecasting")
            .order_by(Experiment.id.desc())
        )
        all_exps = exp_result.scalars().all()
        if not all_exps:
            print("ERROR: no forecasting experiment found.")
            return

        print(f"  Found {len(all_exps)} forecasting experiments")

        # 4. Create explanation artifacts for each forecasting experiment
        for exp in all_exps:
            art_result = await db.execute(
                select(ExplanationArtifact).where(
                    ExplanationArtifact.experiment_id == exp.id
                )
            )
            existing_art = art_result.scalar_one_or_none()
            if existing_art is not None:
                print(f"  Artifact already exists for experiment {exp.id}")
                continue

            # Create explanation artifact for this experiment
            artifact = ExplanationArtifact(
                experiment_id=exp.id,
                workspace_id=exp.workspace_id or ws.id if ws else 1,
                owner_id=user.id,
                version=1,
                workload="forecasting",
                target=exp.target_column or "load",
                scope="global",
                time_resolution="hourly",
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

            # Blocks
            db.add(
                ExplanationBlock(
                    artifact_id=artifact.id,
                    block_id="driver_ranking",
                    kind="driver_ranking",
                    method="temporal_perturbation",
                    method_version="1.0",
                    target=exp.target_column or "load",
                    units="delta",
                    scope="global",
                    inline_payload={
                        "features": [
                            {"feature": "temperature_2m", "importance": 0.42},
                            {"feature": "hour_sin", "importance": 0.28},
                            {"feature": "day_of_week", "importance": 0.18},
                            {"feature": "humidity", "importance": 0.12},
                        ]
                    },
                )
            )
            db.add(
                ExplanationBlock(
                    artifact_id=artifact.id,
                    block_id="residuals",
                    kind="residuals",
                    method="temporal_perturbation",
                    method_version="1.0",
                    target="load_",
                    units="kW",
                    scope="global",
                    inline_payload={
                        "description": "Forecast residuals",
                        "mean_abs_error": 8.76,
                        "max_error": 14.2,
                        "percentile_95": 12.1,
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
                    target="load_",
                    units="kW",
                    scope="global",
                    inline_payload={
                        "p10_coverage": 0.75,
                        "p90_coverage": 0.81,
                        "mean_interval_width": 1.2,
                    },
                )
            )
            db.add(
                ExplanationBlock(
                    artifact_id=artifact.id,
                    block_id="feature_time_attribution",
                    kind="feature_time_attribution",
                    method="temporal_perturbation",
                    method_version="1.0",
                    target="load_",
                    units="delta",
                    scope="global",
                    inline_payload={
                        "features": [
                            "temperature_2m",
                            "hour_sin",
                            "day_of_week",
                            "is_holiday",
                        ],
                        "timesteps": [[0.42, 0.28, 0.18, 0.12] for _ in range(24)],
                    },
                )
            )
            await db.flush()
            print(f"  Created explanation artifact {artifact.id} with 4 blocks")

        # 4b. Create explanation artifact for the optimisation experiment (if any)
        opt_result = await db.execute(
            select(Experiment)
            .where(Experiment.service == "optimisation")
            .order_by(Experiment.id.desc())
        )
        opt_exp = opt_result.scalars().first()
        if opt_exp is not None:
            opt_art_result = await db.execute(
                select(ExplanationArtifact).where(
                    ExplanationArtifact.experiment_id == opt_exp.id
                )
            )
            existing_opt_art = opt_art_result.scalar_one_or_none()
            if existing_opt_art is None:
                opt_artifact = ExplanationArtifact(
                    experiment_id=opt_exp.id,
                    workspace_id=opt_exp.workspace_id or ws.id if ws else 1,
                    owner_id=user.id,
                    version=1,
                    workload="optimisation",
                    target="cost",
                    scope="global",
                    time_resolution="hourly",
                    provider="optimization_native",
                    method_version="1.0",
                    status="ready",
                    quality_summary={
                        "objective_reconstruction": {
                            "value": 0.02,
                            "direction": "lower_is_better",
                        },
                        "constraint_coverage": {
                            "value": 0.96,
                            "direction": "higher_is_better",
                        },
                        "feasibility": {"value": 1.0, "direction": "higher_is_better"},
                    },
                )
                db.add(opt_artifact)
                await db.flush()

                # Objective decomposition — cost, grid, battery degradation
                db.add(
                    ExplanationBlock(
                        artifact_id=opt_artifact.id,
                        block_id="objective_decomposition",
                        kind="objective_decomposition",
                        method="optimization_native",
                        method_version="1.0",
                        target="cost",
                        units="EUR",
                        scope="global",
                        inline_payload={
                            "components": {
                                "grid_import_cost": 812.40,
                                "pv_export_penalty": 145.20,
                                "battery_degradation": 276.96,
                                "demand_charge": 0.0,
                            },
                            "total": 1234.56,
                        },
                    )
                )
                # Constraint activity — transformer limit binding, battery SoC active
                db.add(
                    ExplanationBlock(
                        artifact_id=opt_artifact.id,
                        block_id="constraint_activity",
                        kind="constraint_activity",
                        method="optimization_native",
                        method_version="1.0",
                        target="power",
                        units="kW",
                        scope="global",
                        inline_payload={
                            "constraints": [
                                {
                                    "name": "transformer_capacity",
                                    "status": "binding",
                                    "slack": 0.0,
                                },
                                {
                                    "name": "battery_soc_max",
                                    "status": "active",
                                    "slack": 12.5,
                                },
                                {
                                    "name": "battery_soc_min",
                                    "status": "inactive",
                                    "slack": 45.0,
                                },
                                {
                                    "name": "pv_curtailment_limit",
                                    "status": "binding",
                                    "slack": 0.0,
                                },
                            ]
                        },
                    )
                )
                # Baseline-vs-solution contrast
                db.add(
                    ExplanationBlock(
                        artifact_id=opt_artifact.id,
                        block_id="baseline_contrast",
                        kind="baseline_contrast",
                        method="optimization_native",
                        method_version="1.0",
                        target="cost",
                        units="EUR",
                        scope="global",
                        inline_payload={
                            "baseline_cost": 1890.42,
                            "solution_cost": 1234.56,
                            "savings": 655.86,
                        },
                    )
                )
                await db.flush()
                print(
                    f"  Created optimisation explanation artifact {opt_artifact.id} with 3 blocks"
                )

        # 5. Create agent conversation demo (if none for this user)
        conv_result = await db.execute(
            select(AgentConversation).where(AgentConversation.owner_id == user.id)
        )
        existing_conv = conv_result.scalars().first()

        if existing_conv is None:
            conv = AgentConversation(
                workspace_id=ws.id if ws else 1,
                owner_id=user.id,
                title="Demo: 7-day load forecast",
                state=AgentConversationState.COMPLETED,
            )
            db.add(conv)
            await db.flush()

            # Messages
            db.add(
                AgentMessage(
                    conversation_id=conv.id,
                    role="user",
                    message_type="text",
                    entity_refs=[],
                    citations=[],
                    content="Run a 7-day load forecast for the district",
                )
            )
            db.add(
                AgentMessage(
                    conversation_id=conv.id,
                    role="assistant",
                    message_type="text",
                    entity_refs=[],
                    citations=[],
                    content="TiDE forecast completed. RMSE 12.34 kWh.",
                )
            )
            await db.flush()

            # Inputs + plan
            for field, value in [
                ("service", "forecasting"),
                ("algorithm_ids", ["tide"]),
                ("kpi_ids", ["rmse", "mae"]),
                ("target", exp.target_column or "load"),
            ]:
                db.add(
                    AgentInput(
                        conversation_id=conv.id,
                        field=field,
                        value=value,
                        status="confirmed",
                    )
                )
            await db.flush()

            payload = {
                "service": "forecasting",
                "algorithm_ids": ["tide"],
                "kpi_ids": ["rmse", "mae"],
                "target": exp.target_column or "load",
                "horizon_days": 7,
            }
            content_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            plan = AgentPlan(
                conversation_id=conv.id,
                version=1,
                content_hash=content_hash,
                payload=payload,
                state=AgentPlanState.APPROVED,
                approved_by=user.id,
                approved_at=datetime.now(UTC),
            )
            db.add(plan)
            await db.flush()

            run = AgentRun(
                plan_id=plan.id,
                status=AgentRunState.COMPLETED,
                current_stage="completed",
                progress_pct=100,
                resource_refs={"experiment_id": exp.id},
                idempotency_key=f"demo-run-{uuid.uuid4().hex[:8]}",
                started_at=datetime.now(UTC),
                finished_at=datetime.now(UTC),
            )
            db.add(run)
            await db.flush()
            db.add(
                AgentEvent(
                    run_id=run.id,
                    conversation_id=conv.id,
                    sequence=1,
                    event_type="completed",
                    payload={"status": "completed"},
                )
            )
            await db.flush()
            print(f"  Created conversation {conv.id}, plan {plan.id}, run {run.id}")

        await db.commit()
        print(
            "\nDone. Explanation Lab + agent shell now reference the real TiDE experiment."
        )

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_explanation_demo())
