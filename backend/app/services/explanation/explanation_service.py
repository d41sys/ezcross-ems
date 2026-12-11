"""Explanation service orchestrating template-based and SHAP explanations.

Phase 4: Natural language explanation generation with template-first approach.
Falls back to SHAP feature importance for complex cases.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any, TypeGuard

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.simulation import Simulation
from app.repositories.explanation_repository import get_latest_shap_explanation
from app.repositories.simulation import get_simulation
from app.services.explanation.templates import ExplanationContext, ExplanationTemplate

logger = logging.getLogger(__name__)


def _require_non_negative_int(value: object, field_name: str) -> int:
    """Validate that a value is a non-negative integer (rejecting bool)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{field_name} must be non-negative, got {value}")
    return value


def _coerce_finite_float(
    value: object,
    *,
    field_name: str,
    default: float = 0.0,
) -> float:
    """Coerce a numeric value to a finite float, falling back to default on None."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a finite number, got bool")
    if isinstance(value, int | float):
        parsed = float(value)
    elif isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError as exc:
            raise ValueError(
                f"{field_name} must be a finite number, got {value!r}"
            ) from exc
    else:
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return parsed


def _coerce_optional_finite_float(
    value: object,
    *,
    field_name: str,
) -> float | None:
    """Coerce an optional numeric value to a finite float or None."""
    if value is None:
        return None
    return _coerce_finite_float(value, field_name=field_name)


def _is_non_string_sequence(value: object) -> TypeGuard[Sequence[Any]]:
    """Return True if value is a Sequence other than str/bytes/bytearray."""
    return isinstance(value, Sequence) and not isinstance(
        value, str | bytes | bytearray
    )


class ExplanationService:
    """Service for generating natural language explanations."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def explain_hour(
        self,
        simulation_id: int,
        hour: int,
        level: str = "simple",
    ) -> dict[str, Any]:
        """Generate natural language explanation for a specific hour."""
        _require_non_negative_int(hour, "hour")
        if level not in ExplanationTemplate.VALID_LEVELS:
            raise ValueError(
                f"Invalid explanation level {level!r}; "
                f"expected one of {sorted(ExplanationTemplate.VALID_LEVELS)}"
            )

        simulation = await get_simulation(self.db, simulation_id)
        if simulation is None:
            raise ValueError(f"Simulation {simulation_id} not found")

        status_value = (
            simulation.status.value
            if hasattr(simulation.status, "value")
            else str(simulation.status)
        )
        if status_value != "COMPLETED":
            raise ValueError(
                f"Simulation {simulation_id} not completed (status={status_value})"
            )

        if simulation.dispatch is None or simulation.kpis is None:
            raise ValueError(f"Simulation {simulation_id} has no dispatch or KPIs")

        if not isinstance(simulation.dispatch, list):
            raise ValueError(f"Simulation {simulation_id} has malformed dispatch data")

        if hour >= len(simulation.dispatch):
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
                "context": asdict(context) if level == "detailed" else None,
            }

        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            logger.warning(
                "Template generation failed for simulation=%d hour=%d (%s): %s",
                simulation_id,
                hour,
                type(exc).__name__,
                exc,
                extra={
                    "simulation_id": simulation_id,
                    "hour": hour,
                    "level": level,
                    "error_type": type(exc).__name__,
                },
            )
            return await self._fallback_to_shap(simulation_id, hour)

    async def _fallback_to_shap(self, simulation_id: int, hour: int) -> dict[str, Any]:
        """Fallback to SHAP feature importance when templates fail."""
        shap_explanation = await get_latest_shap_explanation(self.db, simulation_id)

        raw_top_features = (
            shap_explanation.top_features if shap_explanation is not None else None
        )
        top_features = (
            [str(f) for f in raw_top_features[:3]]
            if _is_non_string_sequence(raw_top_features) and raw_top_features
            else []
        )

        if shap_explanation is None or not top_features:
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

        raw_importance = shap_explanation.feature_importance
        feature_importance: Mapping[str, Any] = (
            raw_importance if isinstance(raw_importance, Mapping) else {}
        )

        explanation_parts = [
            f"At hour {hour}:00, the key decision drivers were:",
        ]
        for idx, feature in enumerate(top_features, 1):
            raw_val = feature_importance.get(feature, 0.0)
            try:
                importance = _coerce_finite_float(
                    raw_val, field_name=f"feature_importance.{feature}", default=0.0
                )
            except ValueError as exc:
                logger.warning(
                    "Invalid SHAP importance for simulation=%d feature=%s: %s",
                    simulation_id,
                    feature,
                    exc,
                )
                importance = 0.0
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
        _require_non_negative_int(hour, "hour")
        if simulation.dispatch is None or not isinstance(simulation.dispatch, list):
            raise ValueError(f"Simulation {simulation.id} has no dispatch data")

        if hour >= len(simulation.dispatch):
            raise ValueError(f"Hour {hour} out of range for dispatch data")

        dispatch_hour = simulation.dispatch[hour]
        if not isinstance(dispatch_hour, Mapping):
            raise ValueError(
                f"Simulation {simulation.id} dispatch entry at hour {hour} "
                "must be a mapping"
            )

        pv_kw = _coerce_finite_float(
            dispatch_hour.get("pv_kw"), field_name="pv_kw", default=0.0
        )
        battery_charge_kw = _coerce_finite_float(
            dispatch_hour.get("battery_charge_kw"),
            field_name="battery_charge_kw",
            default=0.0,
        )
        battery_discharge_kw = _coerce_finite_float(
            dispatch_hour.get("battery_discharge_kw"),
            field_name="battery_discharge_kw",
            default=0.0,
        )
        grid_import_kw = _coerce_finite_float(
            dispatch_hour.get("grid_import_kw"),
            field_name="grid_import_kw",
            default=0.0,
        )
        grid_export_kw = _coerce_finite_float(
            dispatch_hour.get("grid_export_kw"),
            field_name="grid_export_kw",
            default=0.0,
        )
        battery_soc = _coerce_optional_finite_float(
            dispatch_hour.get("battery_soc"), field_name="battery_soc"
        )

        raw_forecast = simulation.forecast_data
        forecast_data: Mapping[str, Any] = (
            raw_forecast if isinstance(raw_forecast, Mapping) else {}
        )
        raw_tariffs = forecast_data.get("tariffs")
        tariffs: Mapping[str, Any] = (
            raw_tariffs if isinstance(raw_tariffs, Mapping) else {}
        )
        import_prices = tariffs.get("import_prices")
        if _is_non_string_sequence(import_prices) and hour < len(import_prices):
            price = _coerce_finite_float(
                import_prices[hour], field_name="tariffs.import_prices", default=0.20
            )
        else:
            price = 0.20

        demand = forecast_data.get("demand")
        if _is_non_string_sequence(demand) and hour < len(demand):
            demand_kw = _coerce_finite_float(
                demand[hour], field_name="demand", default=0.0
            )
        elif dispatch_hour.get("demand_kw") is not None:
            # District/network rows (engine HourlyDispatch) carry demand.
            demand_kw = _coerce_finite_float(
                dispatch_hour.get("demand_kw"), field_name="demand_kw", default=0.0
            )
        else:
            # Runs saved without a demand series or per-row demand: recover it
            # from the hour's energy balance.
            demand_kw = max(
                0.0,
                pv_kw
                + grid_import_kw
                + battery_discharge_kw
                - grid_export_kw
                - battery_charge_kw,
            )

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
        if not math.isfinite(cost_impact):
            raise ValueError("Computed cost_impact is non-finite")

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
        _require_non_negative_int(num_assets, "num_assets")
        if not isinstance(has_battery, bool):
            raise ValueError(
                f"has_battery must be a bool, got {type(has_battery).__name__}"
            )
        if battery_capacity_kwh is not None:
            cap = _coerce_finite_float(
                battery_capacity_kwh, field_name="battery_capacity_kwh"
            )
            if cap < 0.0:
                raise ValueError(
                    f"battery_capacity_kwh must be non-negative, got {cap}"
                )
        if isinstance(horizon_hours, bool) or not isinstance(horizon_hours, int):
            raise ValueError(
                f"horizon_hours must be an integer, got {type(horizon_hours).__name__}"
            )
        if horizon_hours <= 0:
            raise ValueError(f"horizon_hours must be positive, got {horizon_hours}")
        if not isinstance(optimization_goal, str) or not optimization_goal.strip():
            raise ValueError("optimization_goal must be a non-empty string")

        # Decision tree for recommendation
        if num_assets == 0:
            return {
                "algorithm": "rule_based",
                "confidence": 0.95,
                "rationale": "No controllable assets - rule-based is sufficient.",
            }

        if num_assets == 1 and has_battery:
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
            if optimization_goal == "cost":
                return {
                    "algorithm": "milp",
                    "confidence": 0.90,
                    "rationale": (
                        "Small problem size. MILP guarantees optimal solution "
                        "within acceptable time (<5s for 8760 hours)."
                    ),
                }
            # balanced
            return {
                "algorithm": "sac",
                "confidence": 0.80,
                "rationale": (
                    "SAC balances speed and optimality for single-building "
                    "scenarios. Use MILP if maximum cost reduction is critical."
                ),
            }

        if num_assets == 1 and not has_battery:
            # Single building without battery (e.g., PV only)
            return {
                "algorithm": "rule_based",
                "confidence": 0.85,
                "rationale": (
                    "Single PV asset with no battery. Simple rule-based dispatch "
                    "achieves near-optimal results with zero compute time."
                ),
            }

        if 1 < num_assets <= 5:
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
            return {
                "algorithm": "milp",
                "confidence": 0.85,
                "rationale": (
                    f"{num_assets} assets. MILP provides optimal dispatch with "
                    "asset coordination. Runtime: 1-10 seconds."
                ),
            }

        # Large multi-asset scenario (num_assets > 5)
        return {
            "algorithm": "sac",
            "confidence": 0.75,
            "rationale": (
                f"{num_assets} assets. SAC scales well to larger problems "
                "with sub-second inference. MILP may be slow for complex scenarios."
            ),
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
        dispatch: Mapping[str, Any],
        prices: Sequence[float],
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
        _require_non_negative_int(hour, "hour")
        if not isinstance(dispatch, Mapping):
            raise TypeError(
                f"dispatch must be a mapping, got {type(dispatch).__name__}"
            )
        if not _is_non_string_sequence(prices):
            raise TypeError(f"prices must be a sequence, got {type(prices).__name__}")
        if level not in ExplanationTemplate.VALID_LEVELS:
            raise ValueError(
                f"Invalid explanation level {level!r}; "
                f"expected one of {sorted(ExplanationTemplate.VALID_LEVELS)}"
            )

        battery_charge = _coerce_finite_float(
            dispatch.get("battery_charge_kw"),
            field_name="battery_charge_kw",
            default=0.0,
        )
        battery_discharge = _coerce_finite_float(
            dispatch.get("battery_discharge_kw"),
            field_name="battery_discharge_kw",
            default=0.0,
        )

        if battery_discharge > 0:
            action = "discharge"
            power_kw = battery_discharge
        elif battery_charge > 0:
            action = "charge"
            power_kw = battery_charge
        else:
            action = "idle"
            power_kw = 0.0

        price = (
            _coerce_finite_float(prices[hour], field_name="prices", default=0.25)
            if hour < len(prices)
            else 0.25
        )

        if action == "discharge":
            cost_impact = -power_kw * price
        elif action == "charge":
            cost_impact = power_kw * price
        else:
            cost_impact = 0.0

        if not math.isfinite(cost_impact):
            raise ValueError("Computed cost_impact is non-finite")

        soc = _coerce_optional_finite_float(
            dispatch.get("battery_soc"), field_name="battery_soc"
        )
        demand_kw = _coerce_finite_float(
            dispatch.get("demand_kw"), field_name="demand_kw", default=0.0
        )
        pv_kw = _coerce_finite_float(
            dispatch.get("pv_kw"), field_name="pv_kw", default=0.0
        )
        grid_import_kw = _coerce_finite_float(
            dispatch.get("grid_import_kw"), field_name="grid_import_kw", default=0.0
        )
        grid_export_kw = _coerce_finite_float(
            dispatch.get("grid_export_kw"), field_name="grid_export_kw", default=0.0
        )

        explanation_context = ExplanationContext(
            hour=hour,
            price=price,
            soc=soc,
            action=action,
            power_kw=power_kw,
            cost_impact=cost_impact,
            demand_kw=demand_kw,
            pv_kw=pv_kw,
            grid_import_kw=grid_import_kw,
            grid_export_kw=grid_export_kw,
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
                "soc": soc,
                "action": action,
                "grid_import": grid_import_kw,
                "grid_export": grid_export_kw,
            },
        }

    @staticmethod
    def explain_simulation(
        dispatch_schedule: Sequence[Mapping[str, Any]],
        prices: Sequence[float],
        level: str = "simple",
    ) -> list[dict[str, Any]]:
        """Generate explanations for all hours in a simulation.

        Args:
            dispatch_schedule: Sequence of dispatch data per hour
            prices: Hourly price schedule
            level: "simple" or "detailed"

        Returns:
            List of hourly explanations
        """
        if not _is_non_string_sequence(dispatch_schedule):
            raise TypeError(
                "dispatch_schedule must be a sequence, "
                f"got {type(dispatch_schedule).__name__}"
            )
        if not _is_non_string_sequence(prices):
            raise TypeError(f"prices must be a sequence, got {type(prices).__name__}")
        if level not in ExplanationTemplate.VALID_LEVELS:
            raise ValueError(
                f"Invalid explanation level {level!r}; "
                f"expected one of {sorted(ExplanationTemplate.VALID_LEVELS)}"
            )

        explanations: list[dict[str, Any]] = []
        for hour, dispatch in enumerate(dispatch_schedule):
            try:
                explanation = ExplanationService.explain_hour_static(
                    hour=hour,
                    dispatch=dispatch,
                    prices=prices,
                    level=level,
                )
                explanations.append(explanation)
            except (KeyError, IndexError, ValueError, TypeError) as exc:
                logger.warning(
                    "Skipping hour=%d during batch simulation explanation (%s): %s",
                    hour,
                    type(exc).__name__,
                    exc,
                )
        return explanations
