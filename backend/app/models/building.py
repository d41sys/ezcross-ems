from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import BuildingType


class Building(Base):
    __tablename__ = "buildings"
    __table_args__ = (Index("ix_buildings_environment", "environment_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    building_type: Mapped[BuildingType] = mapped_column(nullable=False)
    floor_area_m2: Mapped[float] = mapped_column(nullable=False)
    num_floors: Mapped[int] = mapped_column(default=1)
    construction_year: Mapped[int | None] = mapped_column()
    height_m: Mapped[float | None] = mapped_column()
    latitude: Mapped[float | None] = mapped_column()
    longitude: Mapped[float | None] = mapped_column()
    is_energy_hub: Mapped[bool] = mapped_column(Boolean, default=False)
    connected_to_network: Mapped[bool] = mapped_column(Boolean, default=False)
    heating_demand_kwh_m2_yr: Mapped[float | None] = mapped_column()
    cooling_demand_kwh_m2_yr: Mapped[float | None] = mapped_column()
    electricity_demand_kwh_m2_yr: Mapped[float | None] = mapped_column()
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON)
    environment_id: Mapped[int] = mapped_column(
        ForeignKey("environments.id", ondelete="CASCADE")
    )
    lec_id: Mapped[int | None] = mapped_column(
        ForeignKey("lecs.id", ondelete="SET NULL"), nullable=True, index=True
    )
