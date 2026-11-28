from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import ComparisonStatus


class AlgorithmComparison(Base):
    __tablename__ = "algorithm_comparisons"

    id: Mapped[int] = mapped_column(primary_key=True)
    building_id: Mapped[int] = mapped_column(
        ForeignKey("buildings.id", ondelete="CASCADE"),
        nullable=False,
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    pv_factor: Mapped[float] = mapped_column(nullable=False, default=1.0)
    bat_capacity_kwh: Mapped[float] = mapped_column(nullable=False)
    bat_power_kw: Mapped[float] = mapped_column(nullable=False)
    soc_min: Mapped[float] = mapped_column(nullable=False)
    soc_max: Mapped[float] = mapped_column(nullable=False)
    soc_initial: Mapped[float] = mapped_column(nullable=False)
    charge_efficiency: Mapped[float] = mapped_column(nullable=False)
    discharge_efficiency: Mapped[float] = mapped_column(nullable=False)
    power_contract_kw: Mapped[float] = mapped_column(nullable=False)
    status: Mapped[ComparisonStatus] = mapped_column(
        nullable=False,
        default=ComparisonStatus.PENDING,
    )
    task_id: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(String(2000))
    rule_based_dispatch: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    milp_dispatch: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mpc_dispatch: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    rule_based_kpis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    milp_kpis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mpc_kpis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mpc_horizon_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    mpc_step_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    solve_time_s: Mapped[float | None] = mapped_column()
