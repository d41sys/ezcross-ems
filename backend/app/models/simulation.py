from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import SimulationStatus


class Simulation(Base):
    __tablename__ = "simulations"
    __table_args__ = (Index("ix_simulations_strategy", "strategy_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategies.id", ondelete="CASCADE")
    )
    status: Mapped[SimulationStatus] = mapped_column(
        nullable=False, default=SimulationStatus.PENDING
    )
    progress_pct: Mapped[int | None] = mapped_column()
    algorithm_used: Mapped[str | None] = mapped_column(String(50))
    horizon_hours: Mapped[int] = mapped_column(default=24)

    sim_year: Mapped[int | None] = mapped_column()
    pv_factor: Mapped[float] = mapped_column(default=1.0)
    bess_factor: Mapped[float] = mapped_column(default=1.0)
    power_contract_kw: Mapped[float | None] = mapped_column()

    dispatch: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    kpis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    forecast_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    solve_time_s: Mapped[float | None] = mapped_column()
    error_message: Mapped[str | None] = mapped_column(String(2000))
    task_id: Mapped[str | None] = mapped_column(String(255))

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
