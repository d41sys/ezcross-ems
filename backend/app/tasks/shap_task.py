"""Celery task: compute SHAP explanations asynchronously.

Phase 1: Production-ready SHAP computation with Redis caching.
Critical for performance when SHAP takes 5-10s on complex scenarios.

Import path:  app.tasks.shap_task
Task name:    shap.compute_explanation
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="shap.compute_explanation", max_retries=1)  # type: ignore[untyped-decorator]
def compute_shap_task(
    self: Any,
    simulation_id: int,
    algorithm: str,
    force_recompute: bool = False,
) -> dict[str, Any]:
    """Celery task: compute SHAP feature importance for a completed simulation.

    Workflow:
    1. Fetch simulation results and input state from database
    2. Load trained SAC model
    3. Compute SHAP values using KernelExplainer
    4. Aggregate feature importance across hours
    5. Store results in shap_explanations table with cache key (state_hash)
    6. Set expires_at for Redis-style TTL (24h default)

    Args:
        simulation_id: ID of completed simulation
        algorithm: Algorithm name (e.g., "sac", "ppo")
        force_recompute: Force recomputation even if cached

    Returns:
        {"status": "COMPLETED", "simulation_id": 42, "explanation_id": 123}
        {"status": "FAILED", "simulation_id": 42, "error": "..."}
    """
    from pathlib import Path

    from sqlalchemy import select
    from stable_baselines3 import SAC

    from app.core.database import AsyncSessionLocal
    from app.models.simulation import Simulation
    from app.repositories.explanation_repository import (
        create_shap_explanation,
        get_shap_by_state_hash,
    )
    from app.services.cache_service import CacheService
    from app.services.optimization.schemas import ProblemInputs
    from app.services.shap_explainer import ShapExplainerService

    self.update_state(
        state="PROGRESS",
        meta={
            "simulation_id": simulation_id,
            "algorithm": algorithm,
            "status": "Starting SHAP computation...",
        },
    )

    async def _compute() -> dict[str, Any]:
        """Inner async function to compute SHAP explanation.

        Returns:
            dict with status and explanation_id
        """
        async with AsyncSessionLocal() as db:
            # Fetch simulation
            sim_result = await db.execute(
                select(Simulation).where(Simulation.id == simulation_id)
            )
            sim = sim_result.scalar_one_or_none()

            if sim is None:
                raise ValueError(f"Simulation {simulation_id} not found")

            if sim.status != "COMPLETED":
                raise ValueError(
                    f"Simulation {simulation_id} not completed (status: {sim.status})"
                )

            if algorithm not in ["sac", "ppo"]:
                raise ValueError(f"Algorithm {algorithm} does not support SHAP")

            # Compute state hash for caching
            state_dict = {
                "simulation_id": simulation_id,
                "algorithm": algorithm,
                "kpis": sim.kpis,
            }
            state_str = json.dumps(state_dict, sort_keys=True)
            state_hash = hashlib.sha256(state_str.encode()).hexdigest()[:16]

            # Check cache (unless force recompute)
            if not force_recompute:
                cached = await get_shap_by_state_hash(db, state_hash, algorithm)
                if cached is not None:
                    logger.info(
                        "SHAP explanation cache hit: simulation_id=%d state_hash=%s",
                        simulation_id,
                        state_hash,
                    )
                    return {
                        "status": "CACHED",
                        "simulation_id": simulation_id,
                        "explanation_id": cached.id,
                    }

            # Load trained model
            model_path = Path(f"models/{algorithm}/latest.zip")
            if not model_path.exists():
                raise ValueError(f"Model not found: {model_path}")

            model = SAC.load(str(model_path))
            logger.info("Loaded SAC model from %s", model_path)

            # Initialize SHAP explainer service
            cache_service = CacheService()
            shap_service = ShapExplainerService(cache_service)

            # Reconstruct ProblemInputs from simulation data
            from app.services.optimization.schemas import AssetSpec, TariffSchedule

            forecast_data = sim.forecast_data or {}
            horizon = sim.horizon_hours or 24

            # Extract tariff data from forecast_data or use defaults
            import_prices = forecast_data.get("import_prices", [0.25] * horizon)
            export_prices = forecast_data.get("export_prices", [0.10] * horizon)

            # Extract demand and PV forecasts
            demand_forecast = forecast_data.get("demand_forecast", [3.0] * horizon)
            pv_forecast_p50 = forecast_data.get(
                "pv_forecast_p50",
                forecast_data.get("pv_forecast", [0.0] * horizon),
            )

            # Extract asset specs from forecast_data if available
            asset_specs_raw = forecast_data.get("assets", [])
            asset_specs: list[AssetSpec] = []
            for asset_data in asset_specs_raw:
                if isinstance(asset_data, dict):
                    asset_specs.append(
                        AssetSpec(
                            asset_id=asset_data.get("asset_id", 0),
                            asset_type=asset_data.get("asset_type", "BATTERY"),
                            capacity_kw=asset_data.get("capacity_kw", 5.0),
                            capacity_kwh=asset_data.get("capacity_kwh"),
                            soc_min=asset_data.get("soc_min", 0.1),
                            soc_max=asset_data.get("soc_max", 0.9),
                            charge_efficiency=asset_data.get("charge_efficiency", 0.95),
                            discharge_efficiency=asset_data.get(
                                "discharge_efficiency", 0.95
                            ),
                        )
                    )

            inputs = ProblemInputs(
                environment_id=sim.strategy_id or 1,
                horizon_hours=horizon,
                pv_forecast_p50=pv_forecast_p50[:horizon],
                demand_forecast=demand_forecast[:horizon],
                assets=asset_specs,
                tariffs=TariffSchedule(
                    import_prices=import_prices[:horizon],
                    export_prices=export_prices[:horizon],
                ),
            )

            # Parse solution from simulation dispatch
            from app.services.optimization.schemas import HourlyDispatch, KPIs, Solution

            # Convert dispatch dict to HourlyDispatch objects
            dispatch_objs: list[HourlyDispatch] = []
            if isinstance(sim.dispatch, list):
                for hour_data in sim.dispatch:
                    if isinstance(hour_data, dict):
                        dispatch_objs.append(
                            HourlyDispatch(
                                hour=hour_data.get("hour", 0),
                                pv_kw=hour_data.get("pv_kw", 0.0),
                                battery_charge_kw=hour_data.get(
                                    "battery_charge_kw", 0.0
                                ),
                                battery_discharge_kw=hour_data.get(
                                    "battery_discharge_kw", 0.0
                                ),
                                grid_import_kw=hour_data.get("grid_import_kw", 0.0),
                                grid_export_kw=hour_data.get("grid_export_kw", 0.0),
                                battery_soc=hour_data.get("battery_soc", 0.0),
                            )
                        )

            # Convert KPIs dict to KPIs object
            kpis_obj = KPIs(
                total_cost_eur=(
                    sim.kpis.get("total_cost_eur", 0.0) if sim.kpis else 0.0
                ),
                grid_import_kwh=(
                    sim.kpis.get("grid_import_kwh", 0.0) if sim.kpis else 0.0
                ),
                grid_export_kwh=(
                    sim.kpis.get("grid_export_kwh", 0.0) if sim.kpis else 0.0
                ),
                self_consumption_pct=(
                    sim.kpis.get("self_consumption_pct", 0.0) if sim.kpis else 0.0
                ),
                self_sufficiency_pct=(
                    sim.kpis.get("self_sufficiency_pct", 0.0) if sim.kpis else 0.0
                ),
                peak_import_kw=(
                    sim.kpis.get("peak_import_kw", 0.0) if sim.kpis else 0.0
                ),
            )

            solution = Solution(
                algorithm=algorithm,
                status="optimal",
                dispatch=dispatch_objs,
                kpis=kpis_obj,
                solve_time_s=sim.solve_time_s or 0.0,
            )

            # Compute SHAP explanations for first 24 hours
            t0 = time.perf_counter()

            explanations = await shap_service.explain_solution(
                model=model,
                inputs=inputs,
                solution=solution,
                hours=list(range(min(24, len(solution.dispatch)))),
            )

            computation_time = time.perf_counter() - t0

            # Aggregate temporal feature importance
            aggregated = shap_service.aggregate_temporal(explanations, period="daily")
            top_features_list = shap_service.get_top_features(explanations, top_k=5)
            top_features = [feat for feat, _ in top_features_list]

            # Store in database
            explanation = await create_shap_explanation(
                db=db,
                simulation_id=simulation_id,
                algorithm=algorithm,
                state_hash=state_hash,
                feature_importance=aggregated,
                top_features=top_features,
                computation_time_s=computation_time,
                shap_method="KernelExplainer",
                ttl_hours=24,
            )

            logger.info(
                "SHAP computed: sim_id=%d time=%.2fs top_features=%s",
                simulation_id,
                computation_time,
                top_features,
            )

            return {
                "status": "COMPLETED",
                "simulation_id": simulation_id,
                "explanation_id": explanation.id,
                "computation_time_s": computation_time,
                "top_features": top_features,
            }

    try:
        self.update_state(
            state="PROGRESS",
            meta={
                "percent": 30,
                "step": "computing_shap",
                "simulation_id": simulation_id,
            },
        )

        result = run_async_task(_compute)

        self.update_state(
            state="PROGRESS",
            meta={
                "percent": 90,
                "step": "storing_results",
                "simulation_id": simulation_id,
            },
        )

        logger.info(
            "SHAP task completed: simulation_id=%d status=%s",
            simulation_id,
            result["status"],
        )

        return result

    except Exception as exc:
        logger.exception(
            "SHAP task failed: simulation_id=%d algorithm=%s error=%s",
            simulation_id,
            algorithm,
            exc,
        )
        return {
            "status": "FAILED",
            "simulation_id": simulation_id,
            "algorithm": algorithm,
            "error": str(exc),
        }
