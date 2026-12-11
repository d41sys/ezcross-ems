from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import AssetType


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


class SizingRecommendation(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    asset_type: AssetType
    recommended_capacity_kw: float = Field(ge=0.0)
    unit: str = Field(min_length=1)
    rationale: str = Field(min_length=1)

    @field_validator("unit", "rationale")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be empty or whitespace-only")
        return value

    @field_validator("recommended_capacity_kw", mode="before")
    @classmethod
    def _no_bool_capacity(cls, value: Any) -> Any:
        return _reject_bool(value)


class SizingResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    recommendations: list[SizingRecommendation]

    @field_validator("environment_id", mode="before")
    @classmethod
    def _no_bool_environment_id(cls, value: Any) -> Any:
        return _reject_bool(value)
