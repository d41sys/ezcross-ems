"""
Audit logging service for EU AI Act compliance.
Phase 0: Foundation for tracking all AI decisions, human overrides, and system actions.

Article 12 (Record-keeping):
- Automatically log all AI system outputs
- Enable demonstration of compliance
- Retention period as required by regulation

Article 14 (Human oversight):
- Log human override actions
- Track who, what, when, why for all interventions
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.explanation import AIDecision


class AuditService:
    """
    Centralized audit logging for EU AI Act compliance.

    All AI decisions, recommendations, and human overrides flow through this service.
    Provides immutable audit trail for compliance demonstration.
    """

    @staticmethod
    async def log_ai_decision(
        db: AsyncSession,
        simulation_id: int,
        user_id: int,
        algorithm: str,
        decision_type: str,
        input_data: dict[str, Any],
        output_decision: dict[str, Any],
        shap_explanation_id: int | None = None,
    ) -> AIDecision:
        """
        Log an AI decision (optimization run, recommendation, etc.).

        Args:
            simulation_id: Related simulation/experiment
            user_id: User who triggered the decision
            algorithm: Algorithm name (SAC, PPO, MILP, etc.)
            decision_type: "optimization" | "recommendation" | "override"
            input_data: Scenario parameters, constraints
            output_decision: Results, recommendations, actions
            shap_explanation_id: Link to SHAP explanation if available

        Returns:
            Created AIDecision record
        """
        log_entry = AIDecision(
            simulation_id=simulation_id,
            user_id=user_id,
            algorithm=algorithm,
            decision_type=decision_type,
            input_data=input_data,
            output_decision=output_decision,
            shap_explanation_id=shap_explanation_id,
            human_override=False,
            decision_timestamp=datetime.now(UTC),
        )

        db.add(log_entry)
        await db.commit()
        await db.refresh(log_entry)

        return log_entry

    @staticmethod
    async def log_human_override(
        db: AsyncSession,
        decision_log_id: int,
        override_by_user_id: int,
        override_reason: str,
    ) -> AIDecision:
        """
        Log a human override of an AI decision.

        EU AI Act Article 14: Human oversight must be traceable.

        Args:
            decision_log_id: Original AI decision being overridden
            override_by_user_id: User performing override
            override_reason: Free text justification

        Returns:
            Updated AIDecision record with override metadata
        """
        stmt = select(AIDecision).where(AIDecision.id == decision_log_id)
        result = await db.execute(stmt)
        log_entry = result.scalar_one_or_none()

        if not log_entry:
            raise ValueError(f"AIDecision {decision_log_id} not found")

        log_entry.human_override = True
        log_entry.override_by_user_id = override_by_user_id
        log_entry.override_reason = override_reason
        log_entry.override_timestamp = datetime.now(UTC)

        await db.commit()
        await db.refresh(log_entry)

        return log_entry

    @staticmethod
    async def get_audit_trail(
        db: AsyncSession,
        simulation_id: int | None = None,
        user_id: int | None = None,
        algorithm: str | None = None,
        decision_type: str | None = None,
        human_override_only: bool = False,
        limit: int = 100,
    ) -> list[AIDecision]:
        """
        Query audit trail with filters.

        Use cases:
        - Compliance audits: all decisions for a time period
        - User activity review: all decisions by a user
        - Algorithm performance: all decisions for an algorithm
        - Override analysis: all human interventions

        Args:
            simulation_id: Filter by simulation
            user_id: Filter by user
            algorithm: Filter by algorithm
            decision_type: Filter by decision type
            human_override_only: Only show overridden decisions
            limit: Max results

        Returns:
            List of AIDecision records
        """
        stmt = select(AIDecision).order_by(AIDecision.decision_timestamp.desc())

        if simulation_id:
            stmt = stmt.where(AIDecision.simulation_id == simulation_id)
        if user_id:
            stmt = stmt.where(AIDecision.user_id == user_id)
        if algorithm:
            stmt = stmt.where(AIDecision.algorithm == algorithm)
        if decision_type:
            stmt = stmt.where(AIDecision.decision_type == decision_type)
        if human_override_only:
            stmt = stmt.where(AIDecision.human_override == True)  # noqa: E712

        stmt = stmt.limit(limit)

        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def get_override_rate(
        db: AsyncSession,
        algorithm: str | None = None,
    ) -> dict[str, Any]:
        """
        Calculate human override rate for quality monitoring.

        High override rates may indicate:
        - Algorithm producing poor recommendations
        - User trust issues
        - Domain shift (model trained on different data)

        Returns:
            {
                "total_decisions": int,
                "overridden_decisions": int,
                "override_rate": float (0-1),
                "algorithm": str | None,
            }
        """
        stmt = select(AIDecision)
        if algorithm:
            stmt = stmt.where(AIDecision.algorithm == algorithm)

        result = await db.execute(stmt)
        all_logs = list(result.scalars().all())

        total = len(all_logs)
        overridden = sum(1 for log in all_logs if log.human_override)

        return {
            "total_decisions": total,
            "overridden_decisions": overridden,
            "override_rate": overridden / total if total > 0 else 0.0,
            "algorithm": algorithm,
        }
