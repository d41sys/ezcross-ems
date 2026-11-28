"""Explanation service orchestrating template-based and SHAP explanations.

Phase 4: Natural language explanation generation with template-first approach.
Falls back to SHAP feature importance for complex cases.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import Simulation
from app.repositories.explanation_repository import get_latest_shap_explanation
from app.repositories.simulation import get_simulation
from app.services.explanation.templates import ExplanationContext, ExplanationTemplate

logger = logging.getLogger(__name__)


class ExplanationService:
    """Service for generating natural language explanations."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def explain_hour(
        self,
        simulation_id: int,
        hour: int,
        level: str = "simple",
    ) -> dict[str, Any]:
        """Generate natural language explanation for a specific hour."""
        simulation = await get_simulation(self.db, simulation_id)
        if simulation is None:
            raise ValueError(f"Simulation {simulation_id} not found")

        if simulation.status.value != "COMPLETED":
            raise ValueError(
                f"Simulation {simulation_id} not completed "
                f"(status={simulation.status.value})"
            )

        if simulation.dispatch is None or simulation.kpis is None:
            raise ValueError(f"Simulation {simulation_id} has no dispatch or KPIs")

        if hour < 0 or hour >= len(simulation.dispatch):
            raise ValueError(
                f"Hour {hour} out of range "
                f"(dispatch has {len(simulation.dispatch)} hours)"
            )

        context = self._build_context(simulation, hour)

        try:
            explanation_text = ExplanationTemplate.generate(context, level=level)
            template_category = ExplanationTemplate.match_template(context)

            logger.info(
                "Generated %s explanation for simulation=%d hour=%d template=%s",
                level,
                simulation_id,
                hour,
                template_category,
            )

            return {
                "simulation_id": simulation_id,
                "hour": hour,
                "level": level,
                "explanation": explanation_text,
                "template_used": template_category,
                "used_fallback": False,
                "context": context.__dict__ if level == "detailed" else None,
            }

        except Exception as e:
            logger.warning(
                "Template generation failed for simulation=%d hour=%d: %s",
                simulation_id,
                hour,
                str(e),
            )
            return await self._fallback_to_shap(simulation_id, hour)

    async def _fallback_to_shap(self, simulation_id: int, hour: int) -> dict[str, Any]:
        """Fallback to SHAP feature importance when templates fail."""
        shap_explanation = await get_latest_shap_explanation(self.db, simulation_id)

        if shap_explanation is None:
            return {
                "simulation_id": simulation_id,
                "hour": hour,
                "level": "simple",
                "explanation": (
                    f"No detailed explanation available for hour "
                    f"{hour}. Run SHAP analysis for feature "
                    f"importance."
                ),
                "template_used": None,
                "used_fallback": True,
                "context": None,
            }

        top_features = shap_explanation.top_features[:3]
        feature_importance = shap_explanation.feature_importance

        explanation_parts = [
            f"At hour {hour}:00, the key decision drivers were:",
        ]
        for idx, feature in enumerate(top_features, 1):
            importance = feature_importance.get(feature, 0.0)
            explanation_parts.append(
                f"{idx}. {feature.replace('_', ' ').title()}: "
                f"{abs(importance):.1%} importance"
            )
        explanation_parts.append(
            "\n(Note: Feature importance shows correlation, not causation.)"
        )

        return {
            "simulation_id": simulation_id,
            "hour": hour,
            "level": "simple",
            "explanation": "\n".join(explanation_parts),
            "template_used": None,
            "used_fallback": True,
            "shap_top_features": top_features,
            "context": None,
        }

    def _build_context(self, simulation: Simulation, hour: int) -> ExplanationContext:
        """Build explanation context from simulation dispatch data."""
        if simulation.dispatch is None or not isinstance(simulation.dispatch, list):
            raise ValueError(f"Simulation {simulation.id} has no dispatch data")

        if hour >= len(simulation.dispatch):
            raise ValueError(f"Hour {hour} out of range for dispatch data")

        dispatch_hour = simulation.dispatch[hour]

        pv_kw = dispatch_hour.get("pv_kw", 0.0)
        battery_charge_kw = dispatch_hour.get("battery_charge_kw", 0.0)
        battery_discharge_kw = dispatch_hour.get("battery_discharge_kw", 0.0)
        grid_import_kw = dispatch_hour.get("grid_import_kw", 0.0)
        grid_export_kw = dispatch_hour.get("grid_export_kw", 0.0)
        battery_soc = dispatch_hour.get("battery_soc")

        forecast_data = simulation.forecast_data or {}
        import_prices = forecast_data.get("import_prices", [])
        price = import_prices[hour] if hour < len(import_prices) else 0.20

        demand_forecast = forecast_data.get("demand_forecast", [])
        demand_kw = demand_forecast[hour] if hour < len(demand_forecast) else 0.0

        if battery_discharge_kw > 0.1:
            action = "discharge"
            power_kw = battery_discharge_kw
        elif battery_charge_kw > 0.1:
            action = "charge"
            power_kw = battery_charge_kw
        else:
            action = "idle"
            power_kw = 0.0

        cost_impact = grid_import_kw * price - grid_export_kw * price * 0.7

        return ExplanationContext(
            hour=hour,
            price=price,
            soc=battery_soc,
            action=action,
            power_kw=power_kw,
            cost_impact=cost_impact,
            demand_kw=demand_kw,
            pv_kw=pv_kw,
            grid_import_kw=grid_import_kw,
            grid_export_kw=grid_export_kw,
        )

    # -------------------------------------------------------------------------
    # Static Methods (for backward compatibility and testing)
    # -------------------------------------------------------------------------

    @staticmethod
    def recommend_algorithm(
        num_assets: int,
        has_battery: bool,
        battery_capacity_kwh: float | None = None,
        horizon_hours: int = 24,
        optimization_goal: str = "cost",
    ) -> dict[str, Any]:
        """Recommend best algorithm based on scenario characteristics.

        Args:
            num_assets: Number of controllable assets
            has_battery: Whether the scenario includes battery storage
            battery_capacity_kwh: Battery capacity in kWh (if any)
            horizon_hours: Optimization horizon in hours
            optimization_goal: "cost", "speed", or "balanced"

        Returns:
            Dictionary with recommended algorithm, confidence, and rationale
        """
        # Decision tree for recommendation
        if num_assets == 0:
            return {
                "algorithm": "rule_based",
                "confidence": 0.95,
                "rationale": "No controllable assets - rule-based is sufficient.",
            }

        elif num_assets == 1 and has_battery:
            # Single building with battery
            if optimization_goal == "speed":
                return {
                    "algorithm": "sac",
                    "confidence": 0.85,
                    "rationale": (
                        "Single battery asset. SAC provides fast inference "
                        "(<10ms) with near-optimal performance."
                    ),
                }
            elif optimization_goal == "cost":
                return {
                    "algorithm": "milp",
                    "confidence": 0.90,
                    "rationale": (
                        "Small problem size. MILP guarantees optimal solution "
                        "within acceptable time (<5s for 8760 hours)."
                    ),
                }
            else:  # balanced
                return {
                    "algorithm": "sac",
                    "confidence": 0.80,
                    "rationale": (
                        "SAC balances speed and optimality for single-building "
                        "scenarios. Use MILP if maximum cost reduction is critical."
                    ),
                }

        elif num_assets == 1 and not has_battery:
            # Single building without battery (e.g., PV only)
            return {
                "algorithm": "rule_based",
                "confidence": 0.85,
                "rationale": (
                    "Single PV asset with no battery. Simple rule-based dispatch "
                    "achieves near-optimal results with zero compute time."
                ),
            }

        elif num_assets > 1 and num_assets <= 5:
            # Small multi-asset scenario
            if optimization_goal == "speed":
                return {
                    "algorithm": "sac",
                    "confidence": 0.80,
                    "rationale": (
                        f"{num_assets} assets. SAC handles multi-asset coordination "
                        "with fast inference. For guaranteed optimality, use MILP."
                    ),
                }
            else:
                return {
                    "algorithm": "milp",
                    "confidence": 0.85,
                    "rationale": (
                        f"{num_assets} assets. MILP provides optimal dispatch with "
                        "asset coordination. Runtime: 1-10 seconds."
                    ),
                }

        elif num_assets > 5:
            # Large multi-asset scenario
            return {
                "algorithm": "sac",
                "confidence": 0.75,
                "rationale": (
                    f"{num_assets} assets. SAC scales well to larger problems "
                    "with sub-second inference. MILP may be slow for complex scenarios."
                ),
            }

        # Default fallback
        return {
            "algorithm": "sac",
            "confidence": 0.70,
            "rationale": "Default recommendation for general-purpose optimization.",
        }

    @staticmethod
    def get_template_coverage() -> dict[str, Any]:
        """Return template coverage statistics."""
        return {
            "total_templates": 9,
            "template_categories": [
                "battery_discharge_high_price",
                "battery_charge_low_price",
                "battery_charge_excess_pv",
                "battery_idle_soc_limits",
                "battery_idle_neutral_price",
                "grid_import_high_demand",
                "grid_export_excess_generation",
                "perfect_self_consumption",
                "generic_fallback",
            ],
            "target_coverage_pct": 80,
            "fallback_to_shap_pct": 20,
        }

    @staticmethod
    def explain_hour_static(
        hour: int,
        dispatch: dict[str, Any],
        prices: list[float],
        level: str = "simple",
    ) -> dict[str, Any]:
        """Generate explanation for a specific hour (static, no DB required).

        Args:
            hour: Hour index (0-23 or 0-8759)
            dispatch: Dispatch data for this hour
            prices: Hourly price schedule
            level: "simple" or "detailed"

        Returns:
            Dictionary with explanation text, template used, and confidence
        """
        battery_charge = dispatch.get("battery_charge_kw", 0)
        battery_discharge = dispatch.get("battery_discharge_kw", 0)

        if battery_discharge > 0:
            action = "discharge"
            power_kw = battery_discharge
        elif battery_charge > 0:
            action = "charge"
            power_kw = battery_charge
        else:
            action = "idle"
            power_kw = 0

        price = prices[hour] if hour < len(prices) else 0.25

        if action == "discharge":
            cost_impact = -power_kw * price
        elif action == "charge":
            cost_impact = power_kw * price
        else:
            cost_impact = 0.0

        explanation_context = ExplanationContext(
            hour=hour,
            price=price,
            soc=dispatch.get("battery_soc"),
            action=action,
            power_kw=power_kw,
            cost_impact=cost_impact,
            demand_kw=dispatch.get("demand_kw", 0),
            pv_kw=dispatch.get("pv_kw", 0),
            grid_import_kw=dispatch.get("grid_import_kw", 0),
            grid_export_kw=dispatch.get("grid_export_kw", 0),
        )

        explanation_text = ExplanationTemplate.generate(explanation_context, level)
        template_category = ExplanationTemplate.match_template(explanation_context)
        confidence = 0.95 if template_category else 0.70

        return {
            "hour": hour,
            "explanation": explanation_text,
            "template_used": template_category or "fallback",
            "confidence": confidence,
            "level": level,
            "state_snapshot": {
                "price": price,
                "soc": dispatch.get("battery_soc"),
                "action": action,
                "grid_import": dispatch.get("grid_import_kw", 0),
                "grid_export": dispatch.get("grid_export_kw", 0),
            },
        }

    @staticmethod
    def explain_simulation(
        dispatch_schedule: list[dict[str, Any]],
        prices: list[float],
        level: str = "simple",
    ) -> list[dict[str, Any]]:
        """Generate explanations for all hours in a simulation.

        Args:
            dispatch_schedule: List of dispatch data per hour
            prices: Hourly price schedule
            level: "simple" or "detailed"

        Returns:
            List of hourly explanations
        """
        explanations = []
        for hour, dispatch in enumerate(dispatch_schedule):
            try:
                explanation = ExplanationService.explain_hour_static(
                    hour=hour,
                    dispatch=dispatch,
                    prices=prices,
                    level=level,
                )
                explanations.append(explanation)
            except (KeyError, IndexError):
                continue
        return explanations
