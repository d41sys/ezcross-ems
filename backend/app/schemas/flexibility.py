"""Pydantic v2 request and response schemas for Flexibility Region & Market Offers."""

from __future__ import annotations

import math
import re
from datetime import date as dt_date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import Country

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Boolean value is not allowed for numeric fields")
    return value


def _validate_finite_payload(value: Any) -> Any:
    """Iteratively reject NaN/±Inf floats anywhere inside arbitrary payloads."""
    if value is None:
        return value
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, float):
            if not math.isfinite(current):
                raise ValueError(
                    "Payload must not contain NaN or infinite float values"
                )
        elif isinstance(current, dict):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current.keys())
            stack.extend(current.values())
        elif isinstance(current, (list, tuple, set, frozenset)):
            obj_id = id(current)
            if obj_id in seen:
                continue
            seen.add(obj_id)
            stack.extend(current)
    return value


class FlexHour(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    hour: int = Field(ge=0, le=23)
    flex_up_kw: float = Field(ge=0.0)
    flex_down_kw: float = Field(ge=0.0)
    breakdown: dict[str, Any] | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)

    @field_validator(
        "hour",
        "flex_up_kw",
        "flex_down_kw",
        "confidence",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("breakdown")
    @classmethod
    def _finite_breakdown(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        result: dict[str, Any] | None = _validate_finite_payload(value)
        return result


class FlexibilityResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    environment_id: int
    date: str = Field(min_length=1)  # ISO date string YYYY-MM-DD
    hours: list[FlexHour]
    total_flex_up_kw: float = Field(ge=0.0)
    total_flex_down_kw: float = Field(ge=0.0)

    @field_validator(
        "environment_id",
        "total_flex_up_kw",
        "total_flex_down_kw",
        mode="before",
    )
    @classmethod
    def _no_bool_numbers(cls, value: Any) -> Any:
        return _reject_bool(value)

    @field_validator("date")
    @classmethod
    def _validate_iso_date(cls, value: str) -> str:
        if not value.strip() or not _ISO_DATE_RE.fullmatch(value):
            raise ValueError("date must be an ISO date string in YYYY-MM-DD format")
        try:
            dt_date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(
                "date must be a valid calendar date in YYYY-MM-DD format"
            ) from exc
        return value


def _validate_sigma_value(
    value: float | list[float] | None,
) -> float | list[float] | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("forecast_sigma_kw must be a finite number >= 0")
    if isinstance(value, (int, float)):
        fval = float(value)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError("forecast_sigma_kw must be a finite number >= 0")
        return fval
    if len(value) == 0:
        raise ValueError("forecast_sigma_kw list must not be empty")
    out: list[float] = []
    for idx, item in enumerate(value):
        if isinstance(item, bool):
            raise ValueError(f"forecast_sigma_kw[{idx}] must be a finite number >= 0")
        fval = float(item)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError(f"forecast_sigma_kw[{idx}] must be a finite number >= 0")
        out.append(fval)
    return out


class FlexibilityRegionRequest(BaseModel):
    """Request payload for computing an environment's conservative Flexibility Region."""

    environment_id: int = Field(gt=0)
    horizon_steps: int = Field(default=96, ge=1, le=288)
    dt_hours: float = Field(default=0.25, gt=0.0, le=24.0)
    confidence_level: float = Field(default=0.90, gt=0.5, lt=0.999)
    forecast_sigma_kw: float | list[float] | None = Field(default=None)
    grid_limit_kw: float | None = Field(default=None, ge=0.0)
    country_override: Country | None = Field(default=None)

    @field_validator("forecast_sigma_kw")
    @classmethod
    def _check_sigma(
        cls, value: float | list[float] | None
    ) -> float | list[float] | None:
        return _validate_sigma_value(value)


class AssetFlexibilityContribution(BaseModel):
    """Per-asset contribution summary to an aggregated Flexibility Region."""

    asset_id: int
    asset_name: str
    asset_type: str
    building_id: int | None = None
    capacity_kw: float
    storage_kwh: float | None = None
    response_time_s: float
    peak_up_kw: float
    peak_down_kw: float
    energy_up_kwh: float
    energy_down_kwh: float
    share_of_up_pct: float
    share_of_down_pct: float


class FlexibilityRegionResponse(BaseModel):
    """Conservative Flexibility Region response (KER4.2)."""

    environment_id: int
    environment_name: str
    country: Country
    horizon_steps: int
    dt_hours: float
    confidence_level: float
    asset_count: int
    building_count: int
    p_up_kw: list[float]
    p_down_kw: list[float]
    e_up_kwh: list[float]
    e_down_kwh: list[float]
    peak_up_kw: float
    peak_down_kw: float
    total_up_energy_kwh: float
    total_down_energy_kwh: float
    per_asset_contributions: list[AssetFlexibilityContribution]
    raw_region: dict[str, Any]


class MarketOfferGenerationRequest(BaseModel):
    """Request payload for market-product mapping and flex offer generation."""

    environment_id: int = Field(gt=0)
    country: Country | None = Field(default=None)
    horizon_steps: int = Field(default=96, ge=1, le=288)
    dt_hours: float = Field(default=0.25, gt=0.0, le=24.0)
    confidence_level: float = Field(default=0.90, gt=0.5, lt=0.999)
    forecast_sigma_kw: float | list[float] | None = Field(default=None)
    grid_limit_kw: float | None = Field(default=None, ge=0.0)
    products: list[str] | None = Field(default=None)
    price_eur_mwh: list[float] | None = Field(default=None)

    @field_validator("forecast_sigma_kw")
    @classmethod
    def _check_sigma(
        cls, value: float | list[float] | None
    ) -> float | list[float] | None:
        return _validate_sigma_value(value)

    @field_validator("price_eur_mwh")
    @classmethod
    def _check_prices(cls, value: list[float] | None) -> list[float] | None:
        if value is None:
            return None
        if len(value) == 0:
            raise ValueError("price_eur_mwh must not be empty when provided")
        for idx, price in enumerate(value):
            if not math.isfinite(float(price)):
                raise ValueError(f"price_eur_mwh[{idx}] must be finite")
        return [float(p) for p in value]


class FlexOfferItem(BaseModel):
    """Structured market-product eligibility evaluation and flexibility offer."""

    product_code: str
    service_key: str
    market_name: str
    operator: str
    eligible: bool
    eligible_directions: list[str]
    ineligibility_reasons: list[str]
    min_bid_mw: float
    symmetric_required: bool
    max_activation_time_s: float
    min_sustained_minutes: float
    offered_up_kw: float
    offered_down_kw: float
    offered_energy_kwh: float
    estimated_revenue_eur: float
    activation_window_steps: list[int]
    dispatch_schedule_kw: list[float]


class FlexibilityRegionSummary(BaseModel):
    """Compact Flexibility Region summary embedded in MarketOffersResponse."""

    environment_id: int
    environment_name: str
    country: Country
    horizon_steps: int
    dt_hours: float
    confidence_level: float
    asset_count: int
    building_count: int
    peak_up_kw: float
    peak_down_kw: float
    total_up_energy_kwh: float
    total_down_energy_kwh: float
    p_up_kw: list[float]
    p_down_kw: list[float]
    nominal_p_up_kw: list[float]
    nominal_p_down_kw: list[float]
    e_up_kwh: list[float]
    e_down_kwh: list[float]
    per_asset_contributions: list[AssetFlexibilityContribution]


class RecommendedStackItem(BaseModel):
    """One non-overlapping market allocation inside the recommended revenue stack."""

    product_code: str
    service_key: str
    market_name: str
    allocated_up_kw: float
    allocated_down_kw: float
    estimated_revenue_eur: float
    rationale: str


class MarketOffersResponse(BaseModel):
    """Combined Flexibility Region + market-product offers & recommended stack."""

    environment_id: int
    environment_name: str
    country: Country
    flexibility_region: FlexibilityRegionSummary
    offers: list[FlexOfferItem]
    eligible_product_count: int
    total_estimated_revenue_eur: float
    recommended_stack: list[RecommendedStackItem]


class MarketProductRuleItem(BaseModel):
    """Technical pre-qualification requirements for one European market product."""

    country: Country
    product_code: str
    service_key: str
    market_name: str
    operator: str
    min_bid_mw: float
    min_bid_kw: float
    symmetric_required: bool
    mtu_minutes: int
    max_activation_time_s: float
    min_sustained_minutes: float
    notes: str


class MarketProductsResponse(BaseModel):
    """Catalog of European market products and eligibility requirements."""

    country: Country | None = None
    products: list[MarketProductRuleItem]
    by_country: dict[str, list[MarketProductRuleItem]]
