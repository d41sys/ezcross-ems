from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas._validators import (
    STRICT_REQUEST_CONFIG,
    FiniteJsonDict,
    NonBlankStr,
)

ASSET_TYPES = Literal[
    "SOLAR_PV", "BATTERY", "EV_CHARGER", "HEAT_PUMP", "CHP", "BOILER", "SOLAR_THERMAL"
]


class AssetCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=200)
    asset_type: ASSET_TYPES
    capacity_kw: float = Field(gt=0, le=1_000_000)
    storage_kwh: float | None = Field(default=None, ge=0, le=10_000_000)
    efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    building_id: int | None = Field(default=None, gt=0)
    metadata: FiniteJsonDict | None = None


class AssetUpdate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=200)
    capacity_kw: float | None = Field(default=None, gt=0, le=1_000_000)
    storage_kwh: float | None = Field(default=None, ge=0, le=10_000_000)
    efficiency: float | None = Field(default=None, gt=0.0, le=1.0)
    building_id: int | None = Field(default=None, gt=0)
    metadata: FiniteJsonDict | None = None


class AssetResponse(BaseModel):
    id: int
    name: str
    asset_type: str
    capacity_kw: float
    storage_kwh: float | None
    efficiency: float | None
    building_id: int | None
    environment_id: int
    metadata: dict[str, Any] | None = None

    model_config = {"from_attributes": True}

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any) -> "AssetResponse":
        # Asset model uses metadata_ as the Python attribute
        # (column alias for "metadata")
        data = {
            "id": obj.id,
            "name": obj.name,
            "asset_type": (
                obj.asset_type.value
                if hasattr(obj.asset_type, "value")
                else obj.asset_type
            ),
            "capacity_kw": obj.capacity_kw,
            "storage_kwh": obj.storage_kwh,
            "efficiency": obj.efficiency,
            "building_id": obj.building_id,
            "environment_id": obj.environment_id,
            "metadata": obj.metadata_,
        }
        return cls(**data)
