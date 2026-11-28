"""
Explainability and EU AI Act compliance models.
Phase 0: Foundation for XAI platform.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ShapExplanation(Base):
    """
    SHAP feature importance explanations for ML algorithm decisions.
    Cached by state_hash to avoid recomputation (Phase 0 requirement).
    """

    __tablename__ = "shap_explanations"
    __table_args__ = (
        Index("ix_shap_explanations_simulation", "simulation_id"),
        Index("ix_shap_explanations_state_hash", "state_hash"),
        Index("ix_shap_explanations_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulations.id", ondelete="CASCADE")
    )
    algorithm: Mapped[str] = mapped_column(String(50), nullable=False)

    # Caching key (hash of state: scenario + params)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    # SHAP values: {"feature_name": importance_score}
    feature_importance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    # Top 5 features for quick display
    top_features: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    # Computation metadata
    computation_time_s: Mapped[float | None] = mapped_column(Float)
    shap_method: Mapped[str] = mapped_column(
        String(50), default="TreeExplainer"
    )  # TreeExplainer, DeepExplainer, KernelExplainer

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )  # TTL for cache invalidation


class Counterfactual(Base):
    """
    Counterfactual "what-if" analysis results.
    Shows impact of parameter changes on optimization outcomes.
    """

    __tablename__ = "counterfactuals"
    __table_args__ = (Index("ix_counterfactuals_simulation", "simulation_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulations.id", ondelete="CASCADE")
    )

    # Original vs counterfactual parameters
    original_params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    counterfactual_params: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    # Results comparison
    original_cost: Mapped[float] = mapped_column(Float, nullable=False)
    counterfactual_cost: Mapped[float] = mapped_column(Float, nullable=False)
    cost_delta: Mapped[float] = mapped_column(Float, nullable=False)
    cost_delta_pct: Mapped[float] = mapped_column(Float, nullable=False)

    # Additional KPI changes
    kpi_deltas: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AIDecision(Base):
    """
    EU AI Act Article 11: High-risk AI system decision logging.
    Captures all AI-driven optimization decisions for audit trail.
    """

    __tablename__ = "ai_decisions"
    __table_args__ = (
        Index("ix_ai_decisions_simulation", "simulation_id"),
        Index("ix_ai_decisions_user", "user_id"),
        Index("ix_ai_decisions_timestamp", "decision_timestamp"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulations.id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))

    # Decision metadata
    algorithm: Mapped[str] = mapped_column(String(50), nullable=False)
    decision_type: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # "optimization", "recommendation", "override"

    # Input state (anonymized if needed)
    input_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    # Output decision
    output_decision: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    # Explainability reference
    shap_explanation_id: Mapped[int | None] = mapped_column(
        ForeignKey("shap_explanations.id", ondelete="SET NULL")
    )

    # Human oversight
    human_override: Mapped[bool] = mapped_column(default=False)
    override_reason: Mapped[str | None] = mapped_column(Text)
    override_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    override_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Timestamps
    decision_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AlgorithmMetadata(Base):
    """
    Algorithm registry with metadata for smart recommendations.
    Phase 0: Core algorithms only (SAC, PPO, QMIX, Hybrid-MILP, Rule-based, MILP).
    """

    __tablename__ = "algorithm_metadata"
    __table_args__ = (Index("ix_algorithm_metadata_name", "name", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # "rl", "optimization", "heuristic", "hybrid"

    # Scope and performance characteristics
    scope: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # "building", "district", "network"
    typical_speed_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    optimality_pct: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # 70-100% vs optimal

    # XAI capabilities
    explainable: Mapped[bool] = mapped_column(default=True)
    xai_methods: Mapped[list[str]] = mapped_column(
        JSON, nullable=False
    )  # ["shap", "rules", "attention"]

    # Experimental vs production
    is_experimental: Mapped[bool] = mapped_column(
        default=False
    )  # Hidden behind "Show experimental" toggle

    # Recommendation hints
    recommended_for: Mapped[dict[str, Any] | None] = mapped_column(
        JSON
    )  # {"building_count": "1", "speed_priority": "high"}

    # Documentation
    description: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
