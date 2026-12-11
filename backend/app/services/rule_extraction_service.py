"""Service layer for simulation dispatch rule extraction endpoints.

Encapsulates simulation ownership verification, heuristic IF-THEN rule
extraction from dispatch schedules, and KPI persistence.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession as DatabaseSession

from app.models.enums import SimulationStatus
from app.models.simulation import Simulation
from app.repositories.environment import get_environment
from app.repositories.scenario import get_scenario
from app.repositories.simulation import get_simulation
from app.repositories.strategy import get_strategy

__all__ = [
    "DatabaseSession",
    "ExtractedRule",
    "RuleExtractionForbiddenError",
    "RuleExtractionNotFoundError",
    "RuleExtractionResponse",
    "SimulationNotCompletedForRulesError",
    "extract_and_store_simulation_rules",
    "extract_rules_from_dispatch",
    "get_owned_simulation_for_rules",
    "get_stored_simulation_rules",
]

logger = logging.getLogger(__name__)


class ExtractedRule(BaseModel):
    """Single extracted decision rule."""

    condition: str = Field(
        ...,
        description="Human-readable condition (e.g. 'price > 0.25 AND soc > 0.8')",
    )
    action: str = Field(..., description="Recommended action (charge/discharge/idle)")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Rule confidence score")
    samples: int = Field(
        default=0, description="Number of timesteps matching this rule"
    )


class RuleExtractionResponse(BaseModel):
    """Response schema for rule extraction."""

    simulation_id: int
    algorithm: str
    rules: list[ExtractedRule]
    total_rules: int
    fidelity_score: float | None = Field(
        default=None,
        description="Fidelity score if extracted from a trained model",
    )
    extraction_method: str = Field(
        ...,
        description="Method used: 'dispatch_analysis' or 'model_distillation'",
    )


class RuleExtractionNotFoundError(LookupError):
    """Raised when the simulation or a parent resource in its FK chain is missing."""


class RuleExtractionForbiddenError(PermissionError):
    """Raised when the caller does not own the simulation's environment."""


class SimulationNotCompletedForRulesError(ValueError):
    """Raised when rule extraction is requested for a non-COMPLETED simulation."""


def _classify_timesteps(
    power_flow: list[float],
) -> tuple[list[int], list[int], list[int]]:
    """Classify timesteps into charge, discharge, and idle."""
    charge: list[int] = []
    discharge: list[int] = []
    idle: list[int] = []
    for i, power in enumerate(power_flow):
        if power > 0.01:
            charge.append(i)
        elif power < -0.01:
            discharge.append(i)
        else:
            idle.append(i)
    return charge, discharge, idle


def _count_matches(
    timesteps: list[int],
    values: list[float],
    predicate: Callable[[float], bool],
) -> int:
    """Count timesteps where the predicate holds for the value."""
    return sum(1 for i in timesteps if i < len(values) and predicate(values[i]))


def _make_rule(
    condition: str,
    action: str,
    confidence: float,
    samples: int,
    min_confidence: float = 0.3,
) -> ExtractedRule | None:
    """Create a rule if confidence exceeds threshold."""
    if confidence > min_confidence:
        return ExtractedRule(
            condition=condition,
            action=action,
            confidence=round(confidence, 3),
            samples=samples,
        )
    return None


def _battery_capacity_kwh(forecast_data: dict[str, Any] | None) -> float:
    """Total stored battery capacity from the runner's persisted asset specs."""
    assets = (forecast_data or {}).get("assets") or []
    return float(
        sum(
            asset.get("capacity_kwh") or 0.0
            for asset in assets
            if asset.get("asset_type") == "BATTERY"
        )
    )


def extract_rules_from_dispatch(
    dispatch: list[dict[str, Any]],
    forecast_data: dict[str, Any] | None = None,
) -> list[ExtractedRule]:
    """Extract rules by analyzing dispatch patterns.

    Reads the HourlyDispatch rows and forecast_data that simulation_runner
    persists, and derives conditional rules based on price, SOC, and PV
    thresholds.
    """
    if not dispatch:
        return []

    # Positive = charging, negative = discharging.
    power_flow = [
        row.get("battery_charge_kw", 0.0) - row.get("battery_discharge_kw", 0.0)
        for row in dispatch
    ]
    pv_values: list[float] = [row.get("pv_kw", 0.0) for row in dispatch]
    # battery_soc is stored in kWh; the SOC rules use fractions of capacity.
    capacity_kwh = _battery_capacity_kwh(forecast_data)
    soc_values: list[float] = (
        [row.get("battery_soc", 0.0) / capacity_kwh for row in dispatch]
        if capacity_kwh > 0.0
        else []
    )
    tariffs = (forecast_data or {}).get("tariffs") or {}
    prices: list[float] = tariffs.get("import_prices") or [0.20] * len(power_flow)
    charge, discharge, _idle = _classify_timesteps(power_flow)
    if not charge and not discharge:
        return []

    value_sets: dict[str, list[float]] = {
        "prices": prices,
        "soc_values": soc_values,
        "pv_values": pv_values,
    }
    action_timesteps: dict[str, list[int]] = {
        "charge": charge,
        "discharge": discharge,
    }

    rule_defs: list[tuple[str, str, str, Callable[[float], bool]]] = [
        ("price > 0.25", "discharge", "prices", lambda p: p > 0.25),
        ("price < 0.15", "charge", "prices", lambda p: p < 0.15),
        ("soc > 0.8", "discharge", "soc_values", lambda s: s > 0.8),
        ("soc < 0.3", "charge", "soc_values", lambda s: s < 0.3),
        ("pv_generation > 1.0", "charge", "pv_values", lambda v: v > 1.0),
    ]

    rules: list[ExtractedRule] = []
    for condition, action, values_key, predicate in rule_defs:
        timesteps = action_timesteps.get(action, [])
        values = value_sets.get(values_key, [])
        if not timesteps or not values:
            continue
        n = len(timesteps)
        matches = _count_matches(timesteps, values, predicate)
        rule = _make_rule(condition, action, matches / n, matches)
        if rule:
            rules.append(rule)

    rules.sort(key=lambda r: r.confidence, reverse=True)
    return rules


async def get_owned_simulation_for_rules(
    db: DatabaseSession,
    simulation_id: int,
    user_id: int,
) -> Simulation:
    """Load simulation and enforce ownership via Strategy -> Scenario -> Environment."""
    simulation = await get_simulation(db, simulation_id)
    if simulation is None:
        raise RuleExtractionNotFoundError(f"Simulation {simulation_id} not found")

    strategy = await get_strategy(db, simulation.strategy_id)
    if strategy is None:
        raise RuleExtractionNotFoundError("Strategy not found")

    scenario = await get_scenario(db, strategy.scenario_id)
    if scenario is None:
        raise RuleExtractionNotFoundError("Scenario not found")

    environment = await get_environment(db, scenario.environment_id)
    if environment is None or environment.user_id != user_id:
        raise RuleExtractionForbiddenError("Forbidden")

    return simulation


async def extract_and_store_simulation_rules(
    db: DatabaseSession,
    *,
    simulation_id: int,
    user_id: int,
) -> RuleExtractionResponse:
    """Extract rules from a completed simulation and persist them in its KPIs."""
    simulation = await get_owned_simulation_for_rules(db, simulation_id, user_id)

    if simulation.status != SimulationStatus.COMPLETED:
        raise SimulationNotCompletedForRulesError(
            "Simulation must be COMPLETED before extracting rules"
        )

    dispatch = simulation.dispatch or []
    forecast_data = simulation.forecast_data if simulation.forecast_data else None
    rules = extract_rules_from_dispatch(dispatch, forecast_data)

    # Create a new dict so SQLAlchemy tracks the JSON column mutation
    old_kpis = simulation.kpis if simulation.kpis else {}
    new_kpis = {**old_kpis}
    new_kpis["extracted_rules"] = [
        {
            "condition": r.condition,
            "action": r.action,
            "confidence": r.confidence,
            "samples": r.samples,
        }
        for r in rules
    ]
    new_kpis["rule_extraction_method"] = "dispatch_analysis"
    simulation.kpis = new_kpis

    await db.commit()
    await db.refresh(simulation)

    logger.info(
        "Extracted %d rules from simulation %d (method: dispatch_analysis)",
        len(rules),
        simulation_id,
    )

    return RuleExtractionResponse(
        simulation_id=simulation_id,
        algorithm=simulation.algorithm_used or "unknown",
        rules=rules,
        total_rules=len(rules),
        fidelity_score=None,
        extraction_method="dispatch_analysis",
    )


async def get_stored_simulation_rules(
    db: DatabaseSession,
    *,
    simulation_id: int,
    user_id: int,
) -> RuleExtractionResponse:
    """Retrieve previously extracted rules stored in simulation KPIs."""
    simulation = await get_owned_simulation_for_rules(db, simulation_id, user_id)

    kpis = simulation.kpis if simulation.kpis else {}
    stored_rules = kpis.get("extracted_rules", [])
    if not isinstance(stored_rules, list):
        stored_rules = []

    rules = [
        ExtractedRule(
            condition=r.get("condition", ""),
            action=r.get("action", ""),
            confidence=r.get("confidence", 0.0),
            samples=r.get("samples", 0),
        )
        for r in stored_rules
        if isinstance(r, dict)
    ]

    return RuleExtractionResponse(
        simulation_id=simulation_id,
        algorithm=simulation.algorithm_used or "unknown",
        rules=rules,
        total_rules=len(rules),
        fidelity_score=kpis.get("fidelity_score"),
        extraction_method=kpis.get("rule_extraction_method", "dispatch_analysis"),
    )
