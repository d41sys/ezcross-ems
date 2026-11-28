"""Repository for XAI explanations and EU AI Act compliance.

Phase 1: CRUD operations for SHAP, counterfactuals, and AI decision audit logs.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation import AIDecision, Counterfactual, ShapExplanation

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# SHAP Explanations
# -------------------------------------------------------------------------


async def get_latest_shap_explanation(
    db: AsyncSession,
    simulation_id: int,
) -> ShapExplanation | None:
    """Get the most recent SHAP explanation for a simulation."""
    result = await db.execute(
        select(ShapExplanation)
        .where(ShapExplanation.simulation_id == simulation_id)
        .order_by(ShapExplanation.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_shap_by_state_hash(
    db: AsyncSession,
    state_hash: str,
    algorithm: str,
) -> ShapExplanation | None:
    """Get cached SHAP explanation by state hash (cache lookup).

    Only returns non-expired explanations.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    result = await db.execute(
        select(ShapExplanation)
        .where(
            ShapExplanation.state_hash == state_hash,
            ShapExplanation.algorithm == algorithm,
        )
        .where(
            (ShapExplanation.expires_at.is_(None)) | (ShapExplanation.expires_at > now)
        )
        .order_by(ShapExplanation.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_shap_explanation(
    db: AsyncSession,
    simulation_id: int,
    algorithm: str,
    state_hash: str,
    feature_importance: dict[str, Any],
    top_features: list[str],
    computation_time_s: float | None = None,
    shap_method: str = "KernelExplainer",
    ttl_hours: int = 24,
) -> ShapExplanation:
    """Create a new SHAP explanation record with cache TTL."""
    expires_at = (
        datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=ttl_hours)
        if ttl_hours > 0
        else None
    )

    explanation = ShapExplanation(
        simulation_id=simulation_id,
        algorithm=algorithm,
        state_hash=state_hash,
        feature_importance=feature_importance,
        top_features=top_features,
        computation_time_s=computation_time_s,
        shap_method=shap_method,
        expires_at=expires_at,
    )

    db.add(explanation)
    await db.commit()
    await db.refresh(explanation)

    logger.info(
        "Created SHAP explanation: simulation_id=%d algorithm=%s state_hash=%s",
        simulation_id,
        algorithm,
        state_hash[:8],
    )

    return explanation


# -------------------------------------------------------------------------
# Counterfactuals
# -------------------------------------------------------------------------


async def get_counterfactuals_by_simulation(
    db: AsyncSession,
    simulation_id: int,
) -> list[Counterfactual]:
    """Get all counterfactual analyses for a simulation."""
    result = await db.execute(
        select(Counterfactual)
        .where(Counterfactual.simulation_id == simulation_id)
        .order_by(Counterfactual.created_at.desc())
    )
    return list(result.scalars().all())


async def create_counterfactual(
    db: AsyncSession,
    simulation_id: int,
    original_params: dict[str, Any],
    counterfactual_params: dict[str, Any],
    original_cost: float,
    counterfactual_cost: float,
    kpi_deltas: dict[str, Any] | None = None,
) -> Counterfactual:
    """Create a counterfactual 'what-if' analysis record."""
    cost_delta = counterfactual_cost - original_cost
    cost_delta_pct = (cost_delta / original_cost * 100) if original_cost != 0 else 0.0

    counterfactual = Counterfactual(
        simulation_id=simulation_id,
        original_params=original_params,
        counterfactual_params=counterfactual_params,
        original_cost=original_cost,
        counterfactual_cost=counterfactual_cost,
        cost_delta=cost_delta,
        cost_delta_pct=cost_delta_pct,
        kpi_deltas=kpi_deltas,
    )

    db.add(counterfactual)
    await db.commit()
    await db.refresh(counterfactual)

    logger.info(
        "Created counterfactual: simulation_id=%d cost_delta=%.2f (%.1f%%)",
        simulation_id,
        cost_delta,
        cost_delta_pct,
    )

    return counterfactual


# -------------------------------------------------------------------------
# EU AI Act: AI Decision Audit Logs
# -------------------------------------------------------------------------


async def create_ai_decision_log(
    db: AsyncSession,
    simulation_id: int,
    decision_type: str,
    algorithm_used: str,
    input_parameters: dict[str, Any],
    output_decision: dict[str, Any],
    confidence_score: float | None = None,
) -> AIDecision:
    """Create AI decision audit log (EU AI Act compliance)."""
    decision = AIDecision(
        simulation_id=simulation_id,
        decision_type=decision_type,
        algorithm_used=algorithm_used,
        input_parameters=input_parameters,
        output_decision=output_decision,
        confidence_score=confidence_score,
        human_override=False,
    )

    db.add(decision)
    await db.commit()
    await db.refresh(decision)

    logger.info(
        "Logged AI decision: simulation_id=%d type=%s algorithm=%s",
        simulation_id,
        decision_type,
        algorithm_used,
    )

    return decision


async def create_ai_decision_override(
    db: AsyncSession,
    simulation_id: int,
    user_id: int,
    override_reason: str,
    new_parameters: dict[str, Any],
) -> AIDecision:
    """Record human override of AI decision (EU AI Act Article 14).

    This function logs when a user manually overrides an AI-generated
    decision, which is required for high-risk AI systems under EU regulations.
    """
    decision = AIDecision(
        simulation_id=simulation_id,
        user_id=user_id,
        decision_type="optimization_override",
        algorithm="human_override",
        input_data={},
        output_decision=new_parameters,
        human_override=True,
        override_reason=override_reason,
        override_by_user_id=user_id,
    )

    db.add(decision)
    await db.commit()
    await db.refresh(decision)

    logger.info(
        "Logged human override: simulation_id=%d user_id=%d reason='%s'",
        simulation_id,
        user_id,
        override_reason,
    )

    return decision


async def get_ai_decisions_by_simulation(
    db: AsyncSession,
    simulation_id: int,
) -> list[AIDecision]:
    """Get all AI decisions for a simulation (for audit trail)."""
    result = await db.execute(
        select(AIDecision)
        .where(AIDecision.simulation_id == simulation_id)
        .order_by(AIDecision.decision_timestamp.desc())
    )
    return list(result.scalars().all())
