"""SQLAlchemy 2.0 ORM model for structured tariff profiles."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TariffProfile(Base):
    """Persisted structured tariff profile (ToU windows, dynamic strip, or EU capacity tariff)."""

    __tablename__ = "tariff_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workspace_id: Mapped[int | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    country: Mapped[str] = mapped_column(String(8), nullable=False, default="NL")
    tariff_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="tou_windows"
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="EUR")
    demand_charge_eur_per_kw: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    fixed_monthly_eur: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    feed_in_eur_per_kwh: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.07
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
