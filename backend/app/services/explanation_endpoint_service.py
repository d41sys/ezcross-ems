"""Application service backing the XAI explanation and recommendation endpoints.

Encapsulates simulation and environment ownership enforcement across the FK
chain (``Simulation -> Strategy -> Scenario -> Environment.user_id``), SHAP
task orchestration and summary aggregation, counterfactual generation, EU AI
Act human decision override persistence, template-based hourly explanations,
and heuristic algorithm recommendation so that
``app.api.v1.endpoints.explanations`` remains a thin HTTP adapter.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.environment import Environment
from app.models.simulation import Simulation
from app.models.strategy import Strategy
from app.repositories.asset import get_assets
from app.repositories.building import get_buildings
from app.repositories.environment import get_environment
from app.repositories.explanation_repository import (
    create_ai_decision_override,
    get_counterfactuals_by_simulation,
    get_latest_shap_explanation,
)
from app.repositories.scenario import get_scenario
from app.repositories.simulation import get_simulation
from app.repositories.strategy import get_strategy
from app.schemas.explanation import (
    AIDecisionOverrideRequest,
    AIDecisionResponse,
    AlgorithmRecommendationResponse,
    CounterfactualRequest,
    CounterfactualResponse,
    FeatureImportanceSummary,
    HourlyExplanationResponse,
    ScenarioRecommendationResponse,
    ShapExplanationRequest,
    ShapExplanationResponse,
    ShapSummaryResponse,
)
from app.services.counterfactual_service import CounterfactualService
from app.services.explanation.algorithm_recommendation import (
    ScenarioProfile,
    recommend_algorithms,
)
from app.services.explanation.explanation_service import ExplanationService
from app.tasks.shap_task import compute_shap_task

logger = logging.getLogger(__name__)

_COUNTERFACTUAL_OPERATIONAL_ERRORS = (
    RuntimeError,
    KeyError,
    TypeError,
    LookupError,
    ArithmeticError,
    OSError,
    SQLAlchemyError,
)


class ExplanationEndpointError(Exception):
    """Base domain error raised by explanation endpoint orchestration."""


class SimulationNotFoundError(ExplanationEndpointError):
    """Raised when a simulation does not exist or is not owned by the caller."""


class SimulationNotCompletedError(ExplanationEndpointError):
    """Raised when an operation requires a COMPLETED simulation."""


class ExplanationNotFoundError(ExplanationEndpointError):
    """Raised when no SHAP explanation exists for the simulation."""


class EnvironmentNotFoundError(ExplanationEndpointError):
    """Raised when the requested environment does not exist."""


class EnvironmentForbiddenError(ExplanationEndpointError):
    """Raised when the caller does not own the requested environment."""


class ExplanationValidationError(ExplanationEndpointError):
    """Raised when explanation or counterfactual parameters are invalid."""


class CounterfactualGenerationError(ExplanationEndpointError):
    """Raised when counterfactual generation fails unexpectedly."""


class ExplanationEndpointService:
    """Orchestrates XAI explanations, counterfactuals, overrides, and recommendations."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def _get_owned_simulation(
        self,
        simulation_id: int,
        user_id: int,
    ) -> tuple[Simulation, Strategy, Environment]:
        """Load simulation and verify ownership via strategy -> scenario -> env."""
        sim = await get_simulation(self._db, simulation_id)
        if sim is None:
            raise SimulationNotFoundError("Simulation not found")

        strategy = await get_strategy(self._db, sim.strategy_id)
        if strategy is None:
            raise SimulationNotFoundError("Simulation not found")

        scenario = await get_scenario(self._db, strategy.scenario_id)
        if scenario is None:
            raise SimulationNotFoundError("Simulation not found")

        environment = await get_environment(self._db, scenario.environment_id)
        if environment is None or environment.user_id != user_id:
            raise SimulationNotFoundError("Simulation not found")

        return sim, strategy, environment

    async def trigger_shap_computation(
        self,
        simulation_id: int,
        user_id: int,
        request: ShapExplanationRequest,
    ) -> dict[str, Any]:
        """Trigger background SHAP computation or return cached metadata."""
        sim, _, _ = await self._get_owned_simulation(simulation_id, user_id)

        if sim.status.value != "COMPLETED":
            raise SimulationNotCompletedError(
                f"Simulation must be completed. Current status: {sim.status.value}"
            )

        if not request.force_recompute:
            existing = await get_latest_shap_explanation(self._db, simulation_id)
            if existing is not None:
                return {
                    "task_id": None,
                    "simulation_id": simulation_id,
                    "status": "CACHED",
                    "message": "SHAP exists. Use force_recompute=true.",
                    "explanation_id": existing.id,
                }

        algorithm = sim.algorithm_used or "sac"
        task = compute_shap_task.delay(
            simulation_id=simulation_id,
            algorithm=algorithm,
            force_recompute=request.force_recompute,
        )

        logger.info(
            "SHAP computation triggered for simulation %d (task_id=%s, user=%d)",
            simulation_id,
            task.id,
            user_id,
        )

        return {
            "task_id": task.id,
            "simulation_id": simulation_id,
            "status": "PENDING",
            "message": "SHAP computation started in background",
        }

    async def get_shap_explanation(
        self,
        simulation_id: int,
        user_id: int,
    ) -> ShapExplanationResponse:
        """Return latest cached SHAP explanation for an owned simulation."""
        await self._get_owned_simulation(simulation_id, user_id)

        explanation = await get_latest_shap_explanation(self._db, simulation_id)
        if explanation is None:
            raise ExplanationNotFoundError(
                "No SHAP explanation found. Use POST /explanations to compute."
            )

        return ShapExplanationResponse.model_validate(explanation)

    async def get_shap_summary(
        self,
        simulation_id: int,
        user_id: int,
    ) -> ShapSummaryResponse:
        """Return ranked SHAP feature importance summary for an owned simulation."""
        sim, _, _ = await self._get_owned_simulation(simulation_id, user_id)

        explanation = await get_latest_shap_explanation(self._db, simulation_id)
        if explanation is None:
            raise ExplanationNotFoundError("No SHAP explanation found.")

        sorted_features = sorted(
            explanation.feature_importance.items(),
            key=lambda item: abs(item[1]),
            reverse=True,
        )
        feature_summary = [
            FeatureImportanceSummary(
                feature_name=name,
                mean_importance=importance,
                std_importance=abs(importance) * 0.15,
                rank=idx + 1,
            )
            for idx, (name, importance) in enumerate(sorted_features)
        ]

        return ShapSummaryResponse(
            simulation_id=simulation_id,
            algorithm=explanation.algorithm,
            feature_summary=feature_summary,
            num_hours_explained=sim.horizon_hours,
            total_computation_time_s=explanation.computation_time_s,
            created_at=explanation.created_at,
        )

    async def generate_counterfactual(
        self,
        simulation_id: int,
        user_id: int,
        request: CounterfactualRequest,
    ) -> CounterfactualResponse:
        """Generate and persist a parameter-based counterfactual analysis."""
        sim, _, _ = await self._get_owned_simulation(simulation_id, user_id)

        if sim.status.value != "COMPLETED":
            raise SimulationNotCompletedError(
                f"Simulation must be completed. Current status: {sim.status.value}"
            )

        service = CounterfactualService(self._db)
        try:
            await service.generate_counterfactual(
                simulation_id=simulation_id,
                parameter=request.parameter,
                value=request.value,
                ev_load_profile=request.ev_load_profile,
            )
        except ValueError as exc:
            raise ExplanationValidationError(str(exc)) from exc
        except _COUNTERFACTUAL_OPERATIONAL_ERRORS as exc:
            logger.exception(
                "Error generating counterfactual: simulation=%d parameter=%s user=%d",
                simulation_id,
                request.parameter,
                user_id,
            )
            raise CounterfactualGenerationError(
                "Failed to generate counterfactual analysis"
            ) from exc

        logger.info(
            "Counterfactual generated: simulation=%d parameter=%s value=%s user=%d",
            simulation_id,
            request.parameter,
            request.value,
            user_id,
        )

        counterfactuals = await get_counterfactuals_by_simulation(
            self._db, simulation_id
        )
        if not counterfactuals:
            raise CounterfactualGenerationError(
                "Counterfactual generated but not found in database"
            )

        return CounterfactualResponse.model_validate(counterfactuals[0])

    async def list_counterfactuals(
        self,
        simulation_id: int,
        user_id: int,
    ) -> list[CounterfactualResponse]:
        """List all counterfactual analyses for an owned simulation."""
        await self._get_owned_simulation(simulation_id, user_id)
        counterfactuals = await get_counterfactuals_by_simulation(
            self._db, simulation_id
        )
        return [CounterfactualResponse.model_validate(cf) for cf in counterfactuals]

    async def override_ai_decision(
        self,
        simulation_id: int,
        user_id: int,
        request: AIDecisionOverrideRequest,
    ) -> AIDecisionResponse:
        """Record an EU AI Act Article 14 human override on an owned simulation."""
        await self._get_owned_simulation(simulation_id, user_id)

        override = await create_ai_decision_override(
            db=self._db,
            simulation_id=simulation_id,
            user_id=user_id,
            override_reason=request.override_reason,
            new_parameters=request.new_parameters,
        )

        logger.info(
            "AI decision override recorded: simulation=%d user=%d reason='%s'",
            simulation_id,
            user_id,
            request.override_reason,
        )

        return AIDecisionResponse.model_validate(override)

    async def explain_hour(
        self,
        simulation_id: int,
        user_id: int,
        *,
        hour: int,
        level: str = "simple",
    ) -> HourlyExplanationResponse:
        """Generate a template-based (or SHAP fallback) natural language explanation."""
        await self._get_owned_simulation(simulation_id, user_id)

        service = ExplanationService(self._db)
        try:
            result = await service.explain_hour(
                simulation_id=simulation_id,
                hour=hour,
                level=level,
            )
        except ValueError as exc:
            raise ExplanationValidationError(str(exc)) from exc

        logger.info(
            "Explanation generated: simulation=%d hour=%d level=%s fallback=%s",
            simulation_id,
            hour,
            level,
            result.get("used_fallback", False),
        )

        return HourlyExplanationResponse(**result)

    async def get_algorithm_recommendation(
        self,
        environment_id: int,
        user_id: int,
        *,
        horizon_hours: int = 24,
        speed_preference: float = 0.5,
    ) -> ScenarioRecommendationResponse:
        """Build a ScenarioProfile for an owned environment and rank algorithms."""
        environment = await get_environment(self._db, environment_id)
        if environment is None:
            raise EnvironmentNotFoundError(f"Environment {environment_id} not found")

        if environment.user_id != user_id:
            raise EnvironmentForbiddenError("Not authorized to access this environment")

        assets = await get_assets(self._db, environment_id)
        buildings = await get_buildings(self._db, environment_id)

        has_battery = any(a.asset_type.value == "BATTERY" for a in assets)
        battery_capacity_kwh = sum(
            (a.storage_kwh or 0.0) for a in assets if a.asset_type.value == "BATTERY"
        )
        has_pv = any(a.asset_type.value == "SOLAR_PV" for a in assets)
        pv_capacity_kw = sum(
            a.capacity_kw for a in assets if a.asset_type.value == "SOLAR_PV"
        )
        has_ev_charger = any(a.asset_type.value == "EV_CHARGER" for a in assets)
        has_heat_pump = any(a.asset_type.value == "HEAT_PUMP" for a in assets)

        scope = "LEC" if environment.environment_type.value == "LEC" else "BUILDING"

        profile = ScenarioProfile(
            scope=scope,
            num_buildings=len(buildings),
            num_lecs=0,
            has_battery=has_battery,
            battery_capacity_kwh=battery_capacity_kwh,
            has_pv=has_pv,
            pv_capacity_kw=pv_capacity_kw,
            has_ev_charger=has_ev_charger,
            has_heat_pump=has_heat_pump,
            horizon_hours=horizon_hours,
            total_demand_kw=sum(
                a.capacity_kw
                for a in assets
                if a.asset_type.value not in ("SOLAR_PV", "BATTERY")
            ),
            speed_preference=speed_preference,
        )

        recommendations = recommend_algorithms(profile)

        logger.info(
            "Algorithm recommendation: environment=%d scope=%s buildings=%d recommended=%s",
            environment_id,
            scope,
            len(buildings),
            recommendations[0].algorithm if recommendations else "none",
        )

        return ScenarioRecommendationResponse(
            environment_id=environment_id,
            recommendations=[
                AlgorithmRecommendationResponse(**r.to_dict()) for r in recommendations
            ],
            scenario_summary={
                "scope": scope,
                "num_buildings": len(buildings),
                "num_assets": len(assets),
                "has_battery": has_battery,
                "battery_capacity_kwh": battery_capacity_kwh,
                "has_pv": has_pv,
                "pv_capacity_kw": pv_capacity_kw,
                "horizon_hours": horizon_hours,
            },
        )


def get_explanation_endpoint_service(
    db: AsyncSession = Depends(get_db),
) -> ExplanationEndpointService:
    """FastAPI dependency provider for ExplanationEndpointService."""
    return ExplanationEndpointService(db)
