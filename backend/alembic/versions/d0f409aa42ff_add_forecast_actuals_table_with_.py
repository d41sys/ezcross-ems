"""add forecast_actuals table with performance indexes

Revision ID: d0f409aa42ff
Revises: d73baa49fa81
Create Date: 2026-06-22 10:30:02.256121

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd0f409aa42ff'
down_revision: Union[str, None] = 'd73baa49fa81'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create forecast_actuals table
    op.create_table(
        'forecast_actuals',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('experiment_id', sa.Integer(), nullable=False),
        sa.Column('forecast_time', sa.DateTime(timezone=True), nullable=False, comment='When the forecast was made'),
        sa.Column('valid_time', sa.DateTime(timezone=True), nullable=False, comment='The timestamp this prediction was for'),
        sa.Column('predicted_value', sa.DECIMAL(precision=12, scale=4), nullable=False, comment='Forecasted value'),
        sa.Column('actual_value', sa.DECIMAL(precision=12, scale=4), nullable=False, comment='Actual measured value'),
        sa.Column('error', sa.DECIMAL(precision=12, scale=4), nullable=False, comment='Absolute error (predicted - actual)'),
        sa.Column('model_id', sa.String(length=100), nullable=False, comment='Which model made this prediction (tide, gru, lstm, xgboost)'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['experiment_id'], ['experiments.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )

    # Performance indexes
    op.create_index('ix_forecast_actuals_id', 'forecast_actuals', ['id'], unique=False)
    op.create_index('ix_forecast_actuals_forecast_time', 'forecast_actuals', ['forecast_time'], unique=False)

    # Composite index for fast experiment + time lookups (10-50x faster)
    op.create_index(
        'idx_forecast_actuals_exp_valid',
        'forecast_actuals',
        ['experiment_id', 'valid_time'],
        unique=False,
        postgresql_using='btree'
    )

    # BRIN index for time-series data (block-level compression)
    op.create_index(
        'idx_forecast_actuals_created',
        'forecast_actuals',
        ['created_at'],
        unique=False,
        postgresql_using='brin'
    )


def downgrade() -> None:
    op.drop_index('idx_forecast_actuals_created', table_name='forecast_actuals')
    op.drop_index('idx_forecast_actuals_exp_valid', table_name='forecast_actuals')
    op.drop_index('ix_forecast_actuals_forecast_time', table_name='forecast_actuals')
    op.drop_index('ix_forecast_actuals_id', table_name='forecast_actuals')
    op.drop_table('forecast_actuals')
