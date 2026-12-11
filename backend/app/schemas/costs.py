from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _require_non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be empty or whitespace-only")
    return value


class AssetCostItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    asset_id: int
    asset_name: str = Field(min_length=1)
    asset_type: str = Field(min_length=1)
    capacity_kw: float = Field(ge=0.0)
    capex_eur: float = Field(ge=0.0)
    annual_opex_eur: float = Field(ge=0.0)
    lcoe_eur_per_kwh: float | None = Field(default=None, ge=0.0)

    @field_validator(
        "asset_id",
        "capacity_kw",
        "capex_eur",
        "annual_opex_eur",
        "lcoe_eur_per_kwh",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("asset_name", "asset_type")
    @classmethod
    def _non_blank_strings(cls, value: str) -> str:
        return _require_non_blank(value)


class ProjectCostSummary(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    total_capex_eur: float = Field(ge=0.0)
    total_annual_opex_eur: float = Field(ge=0.0)
    npv_eur: float
    simple_payback_years: float = Field(ge=0.0)
    items: list[AssetCostItem]

    @field_validator(
        "total_capex_eur",
        "total_annual_opex_eur",
        "npv_eur",
        "simple_payback_years",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)


class CostCalculateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    discount_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    annual_revenue_eur: float = Field(default=0.0, ge=0.0)

    @field_validator("discount_rate", "annual_revenue_eur", mode="before")
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)
