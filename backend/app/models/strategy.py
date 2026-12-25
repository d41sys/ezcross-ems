from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AlgorithmType, SimulationScope


class Strategy(Base):
    __tablename__ = "strategies"
    __table_args__ = (
        Index("ix_strategies_scenario", "scenario_id"),
        CheckConstraint(
            "(scope = 'BUILDING' AND building_id IS NOT NULL AND lec_id IS NULL) OR "
            "(scope = 'LEC' AND lec_id IS NOT NULL AND building_id IS NULL) OR "
            "(scope = 'NETWORK' AND building_id IS NULL AND lec_id IS NULL)",
            name="ck_strategy_scope_target",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    scenario_id: Mapped[int] = mapped_column(
        ForeignKey("scenarios.id", ondelete="CASCADE")
    )
    scope: Mapped[SimulationScope] = mapped_column(nullable=False)
    # A strategy cannot outlive its target: ck_strategy_scope_target needs the id.
    building_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "buildings.id", ondelete="CASCADE", name="strategies_building_id_fkey"
        )
    )
    lec_id: Mapped[int | None] = mapped_column(
        ForeignKey("lecs.id", ondelete="CASCADE", name="strategies_lec_id_fkey")
    )
    algorithm: Mapped[AlgorithmType] = mapped_column(nullable=False)
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
