"""Rule extraction API endpoint.

Phase 5: Extract interpretable IF-THEN rules from completed simulation
dispatch schedules for compliance reporting and human understanding.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import User
from app.models.environment import Environment
from app.models.scenario import Scenario
from app.models.simulation import Simulation
from app.models.strategy import Strategy

logger = logging.getLogger(__name__)

router = APIRouter(tags=["rule-extraction"])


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


def _extract_rules_from_dispatch(
    dispatch: dict[str, Any],
    forecast_data: dict[str, Any] | None = None,
) -> list[ExtractedRule]:
    """Extract rules by analyzing dispatch patterns.

    This is a heuristic approach that examines the dispatch schedule
    to derive conditional rules based on price, SOC, and PV thresholds.

    Args:
        dispatch: Simulation dispatch schedule with hourly actions
        forecast_data: Forecast data including prices and PV generation

    Returns:
        List of extracted rules sorted by confidence
    """
    if not dispatch or not isinstance(dispatch, dict):
        return []

    power_flow = dispatch.get("power_flow", dispatch.get("battery_power", []))
    if not power_flow:
        return []

    prices: list[float] = []
    soc_values: list[float] = []
    pv_values: list[float] = []

    if forecast_data:
        prices = forecast_data.get("price_forecast", forecast_data.get("prices", []))
        pv_values = forecast_data.get(
            "pv_forecast_p50",
            forecast_data.get("pv_forecast", []),
        )
        soc_values = forecast_data.get("soc_history", [])

    if not prices:
        prices = [0.20] * len(power_flow)

    charge, discharge, _idle = _classify_timesteps(power_flow)
    if not charge and not discharge:
        return []

    # Value sources and action timestep mapping for data-driven rules
    value_sets: dict[str, list[float]] = {
        "prices": prices,
        "soc_values": soc_values,
        "pv_values": pv_values,
    }
    action_timesteps: dict[str, list[int]] = {
        "charge": charge,
        "discharge": discharge,
    }

    # (condition, action, values_key, predicate)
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


@router.post(
    "/simulations/{simulation_id}/extract-rules",
    response_model=RuleExtractionResponse,
    status_code=status.HTTP_200_OK,
)
async def extract_rules(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RuleExtractionResponse:
    """Extract interpretable IF-THEN rules from a completed simulation.

    Analyzes the dispatch schedule to derive conditional rules based on
    price, state-of-charge, and PV generation thresholds. Rules are
    stored in the simulation KPIs for use by the compliance report.

    Args:
        simulation_id: ID of a completed simulation

    Returns:
        Extracted rules with confidence scores and extraction method
    """
    # Fetch and verify ownership
    result = await db.execute(select(Simulation).where(Simulation.id == simulation_id))
    simulation = result.scalar_one_or_none()
    if simulation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Simulation {simulation_id} not found",
        )

    # Ownership check via FK chain: Simulation → Strategy → Scenario → Environment
    strategy_result = await db.execute(
        select(Strategy).where(Strategy.id == simulation.strategy_id)
    )
    strategy = strategy_result.scalar_one_or_none()
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found",
        )
    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )
    env_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = env_result.scalar_one_or_none()
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    if simulation.status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Simulation must be COMPLETED before extracting rules",
        )

    dispatch = simulation.dispatch if simulation.dispatch else {}
    forecast_data = simulation.forecast_data if simulation.forecast_data else None

    # Extract rules from dispatch analysis
    rules = _extract_rules_from_dispatch(dispatch, forecast_data)

    # Store rules in simulation KPIs for compliance report
    # Create a new dict to ensure SQLAlchemy detects the JSON column change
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


@router.get(
    "/simulations/{simulation_id}/extracted-rules",
    response_model=RuleExtractionResponse,
)
async def get_extracted_rules(
    simulation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RuleExtractionResponse:
    """Retrieve previously extracted rules for a simulation.

    Returns rules stored by a prior POST /extract-rules call,
    or indicates that no rules have been extracted yet.

    Args:
        simulation_id: ID of the simulation

    Returns:
        Previously extracted rules, or empty list if none exist
    """
    result = await db.execute(select(Simulation).where(Simulation.id == simulation_id))
    simulation = result.scalar_one_or_none()
    if simulation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Simulation {simulation_id} not found",
        )

    # Ownership check via FK chain: Simulation → Strategy → Scenario → Environment
    strategy_result = await db.execute(
        select(Strategy).where(Strategy.id == simulation.strategy_id)
    )
    strategy = strategy_result.scalar_one_or_none()
    if strategy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Strategy not found",
        )
    scenario_result = await db.execute(
        select(Scenario).where(Scenario.id == strategy.scenario_id)
    )
    scenario = scenario_result.scalar_one_or_none()
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )
    env_result = await db.execute(
        select(Environment).where(Environment.id == scenario.environment_id)
    )
    environment = env_result.scalar_one_or_none()
    if environment is None or environment.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    kpis = simulation.kpis if simulation.kpis else {}
    stored_rules = kpis.get("extracted_rules", [])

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
