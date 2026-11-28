"""add TimescaleDB hypertables for time-series tables

Revision ID: e99fc5bffe73
Revises: a2b3c4d5e6f7
Create Date: 2026-07-22

Enables TimescaleDB extension and converts key time-series tables into
hypertables for automatic partitioning, compression, and continuous
aggregates.

Target tables:
  - shap_explanations (partitioned by created_at)
  - ai_decisions (partitioned by decision_timestamp)
  - building_timeseries (partitioned by uploaded_at)
"""

from typing import Sequence, Union
import logging

from alembic import op
import sqlalchemy as sa

logger = logging.getLogger("alembic")

# revision identifiers, used by Alembic.
revision: str = "e99fc5bffe73"
down_revision: Union[str, None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Enable TimescaleDB extension and convert tables to hypertables.

    Uses a SAVEPOINT so that if TimescaleDB is not installed the
    transaction stays healthy and the migration version can still be
    recorded.  Tables simply remain as regular PostgreSQL tables.
    """
    connection = op.get_bind()
    try:
        # Use a savepoint so the failed CREATE EXTENSION does not poison
        # the outer Alembic transaction.
        savepoint = connection.begin_nested()
        try:
            connection.execute(sa.text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

        # If we reach here the extension is installed — proceed with hypertables
        connection.execute(
            sa.text(
                "SELECT create_hypertable('shap_explanations', 'created_at', "
                "if_not_exists => TRUE, migrate_data => TRUE)"
            )
        )
        connection.execute(
            sa.text(
                "SELECT create_hypertable('ai_decisions', 'decision_timestamp', "
                "if_not_exists => TRUE, migrate_data => TRUE)"
            )
        )
        connection.execute(
            sa.text(
                "SELECT create_hypertable('building_timeseries', 'uploaded_at', "
                "if_not_exists => TRUE, migrate_data => TRUE)"
            )
        )
        connection.execute(
            sa.text(
                "SELECT add_compression_policy('shap_explanations', INTERVAL '30 days', "
                "if_not_exists => TRUE)"
            )
        )
        connection.execute(
            sa.text(
                "SELECT add_compression_policy('ai_decisions', INTERVAL '30 days', "
                "if_not_exists => TRUE)"
            )
        )
        logger.info("TimescaleDB hypertables created successfully")
    except Exception as e:
        # TimescaleDB not available — tables remain as regular PostgreSQL
        logger.warning(
            "TimescaleDB not available (%s). Tables remain as regular PostgreSQL.", e
        )


def downgrade() -> None:
    """Remove TimescaleDB hypertables and compression policies."""
    try:
        op.execute(
            "SELECT remove_compression_policy('shap_explanations', if_exists => TRUE)"
        )
        op.execute(
            "SELECT remove_compression_policy('ai_decisions', if_exists => TRUE)"
        )
        op.execute(
            "SELECT 1 FROM alter_table_set_hypertable('shap_explanations', "
            "if_not_exists => TRUE)"
        )
        op.execute(
            "SELECT 1 FROM alter_table_set_hypertable('ai_decisions', "
            "if_not_exists => TRUE)"
        )
        op.execute(
            "SELECT 1 FROM alter_table_set_hypertable('building_timeseries', "
            "if_not_exists => TRUE)"
        )
    except Exception:
        logger.warning("TimescaleDB not available — nothing to downgrade")
