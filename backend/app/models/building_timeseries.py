from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import ProfileKind


class BuildingTimeSeries(Base):
    __tablename__ = "building_timeseries"
    __table_args__ = (
        Index(
            "ix_building_timeseries_building_kind_year", "building_id", "kind", "year"
        ),
        UniqueConstraint(
            "building_id",
            "kind",
            "year",
            name="uq_building_timeseries_building_kind_year",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    building_id: Mapped[int] = mapped_column(
        ForeignKey("buildings.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[ProfileKind] = mapped_column(nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    cadence_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="kW")
    values: Mapped[list[float]] = mapped_column(JSONB, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
