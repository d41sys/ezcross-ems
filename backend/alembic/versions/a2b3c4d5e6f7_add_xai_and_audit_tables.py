"""add XAI and EU AI Act compliance tables

Revision ID: a2b3c4d5e6f7
Revises: f9c0a1b2d3e4
Create Date: 2026-07-22

Adds tables for explainable AI (SHAP explanations, counterfactuals),
EU AI Act compliance (audit logs, AI decisions with human override),
and algorithm metadata registry.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a2b3c4d5e6f7"
down_revision: str | None = "033df15d29ef"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Note: TimescaleDB extension must be manually enabled in PostgreSQL first:
    # docker exec digires-postgres psql -U digires -d digires -c "CREATE EXTENSION IF NOT EXISTS timescaledb"
    
    # ========================================================================
    # 1. ShapExplanation table (matches model: ShapExplanation)
    # Table name: shap_explanations (plural, matching __tablename__)
    # ========================================================================
    op.create_table(
        "shap_explanations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("simulation_id", sa.Integer(), nullable=False),
        sa.Column("algorithm", sa.String(length=50), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False, comment="SHA-256 of input state for cache lookup"),
        sa.Column("feature_importance", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="Dict of {feature_name: importance_score}"),
        sa.Column("top_features", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="Top 5 feature names for quick display"),
        sa.Column("computation_time_s", sa.Float(), nullable=True),
        sa.Column("shap_method", sa.String(length=50), nullable=False, server_default=sa.text("'TreeExplainer'"), comment="TreeExplainer, DeepExplainer, or KernelExplainer"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True, comment="TTL for cache invalidation"),
        sa.ForeignKeyConstraint(["simulation_id"], ["simulations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_shap_explanations_simulation", "shap_explanations", ["simulation_id"])
    op.create_index("ix_shap_explanations_state_hash", "shap_explanations", ["state_hash"])
    op.create_index("ix_shap_explanations_created", "shap_explanations", ["created_at"])

    # ========================================================================
    # 2. Counterfactual table (matches model: Counterfactual)
    # Table name: counterfactuals
    # ========================================================================
    op.create_table(
        "counterfactuals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("simulation_id", sa.Integer(), nullable=False),
        sa.Column("original_params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("counterfactual_params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("original_cost", sa.Float(), nullable=False),
        sa.Column("counterfactual_cost", sa.Float(), nullable=False),
        sa.Column("cost_delta", sa.Float(), nullable=False),
        sa.Column("cost_delta_pct", sa.Float(), nullable=False),
        sa.Column("kpi_deltas", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["simulation_id"], ["simulations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_counterfactuals_simulation", "counterfactuals", ["simulation_id"])

    # ========================================================================
    # 3. AIDecision table (EU AI Act compliance, matches model: AIDecision)
    # Table name: ai_decisions
    # ========================================================================
    op.create_table(
        "ai_decisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("simulation_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("algorithm", sa.String(length=50), nullable=False),
        sa.Column("decision_type", sa.String(length=50), nullable=False, comment="'optimization', 'recommendation', 'override'"),
        sa.Column("input_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="Input state (anonymized if needed)"),
        sa.Column("output_decision", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="Full decision output"),
        sa.Column("shap_explanation_id", sa.Integer(), nullable=True),
        sa.Column("human_override", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("override_reason", sa.Text(), nullable=True),
        sa.Column("override_by_user_id", sa.Integer(), nullable=True),
        sa.Column("override_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_timestamp", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["simulation_id"], ["simulations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shap_explanation_id"], ["shap_explanations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["override_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_decisions_simulation", "ai_decisions", ["simulation_id"])
    op.create_index("ix_ai_decisions_user", "ai_decisions", ["user_id"])
    op.create_index("ix_ai_decisions_timestamp", "ai_decisions", ["decision_timestamp"])

    # ========================================================================
    # 4. AlgorithmMetadata table (matches model: AlgorithmMetadata)
    # Table name: algorithm_metadata
    # ========================================================================
    op.create_table(
        "algorithm_metadata",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=False, comment="'rl', 'optimization', 'heuristic', 'hybrid'"),
        sa.Column("scope", sa.String(length=50), nullable=False, comment="'building', 'district', 'network'"),
        sa.Column("typical_speed_ms", sa.Integer(), nullable=False),
        sa.Column("optimality_pct", sa.Integer(), nullable=False, comment="70-100% vs optimal"),
        sa.Column("explainable", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("xai_methods", postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment="['shap', 'rules', 'attention']"),
        sa.Column("is_experimental", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("recommended_for", postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='{"building_count": "1", "speed_priority": "high"}'),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_algorithm_metadata_name", "algorithm_metadata", ["name"], unique=True)

    # ========================================================================
    # 5. Enable TimescaleDB hypertable for shap_explanations (time-series)
    # Disabled for now - asyncpg has issues with TimescaleDB function calls
    # Can be manually enabled later with:
    # SELECT create_hypertable('shap_explanations', 'created_at', if_not_exists => TRUE);
    # ========================================================================
    pass


def downgrade() -> None:
    """Drop tables in reverse order."""
    # Drop indexes and tables
    op.drop_index("ix_algorithm_metadata_name", table_name="algorithm_metadata")
    op.drop_table("algorithm_metadata")

    op.drop_index("ix_ai_decisions_timestamp", table_name="ai_decisions")
    op.drop_index("ix_ai_decisions_user", table_name="ai_decisions")
    op.drop_index("ix_ai_decisions_simulation", table_name="ai_decisions")
    op.drop_table("ai_decisions")

    op.drop_index("ix_counterfactuals_simulation", table_name="counterfactuals")
    op.drop_table("counterfactuals")

    op.drop_index("ix_shap_explanations_created", table_name="shap_explanations")
    op.drop_index("ix_shap_explanations_state_hash", table_name="shap_explanations")
    op.drop_index("ix_shap_explanations_simulation", table_name="shap_explanations")
    op.drop_table("shap_explanations")
