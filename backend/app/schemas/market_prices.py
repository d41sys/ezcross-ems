"""Pydantic v2 schemas for day-ahead electricity market price feeds."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.datasets import DatasetResponse


class BiddingZoneRead(BaseModel):
    """Metadata for a supported European electricity bidding zone."""

    code: str
    name: str
    country: str
    eic: str
    currency: str
    default_resolution_minutes: int


class DayAheadPricePoint(BaseModel):
    """Single day-ahead settlement interval price point."""

    timestamp: str
    price_eur_mwh: float
    price_eur_kwh: float


class DayAheadPriceSummary(BaseModel):
    """Summary statistics computed over a day-ahead price series."""

    mean_eur_mwh: float
    min_eur_mwh: float
    max_eur_mwh: float
    peak_spread_eur_mwh: float
    negative_price_steps: int
    step_count: int


class DayAheadPriceResponse(BaseModel):
    """Day-ahead price series response with summary KPIs and attribution."""

    zone: str
    country: str
    currency: str
    start_date: date
    end_date: date
    resolution_minutes: int
    native_resolution_minutes: int
    source: str
    cached: bool
    summary: DayAheadPriceSummary
    points: list[DayAheadPricePoint]


class SaveTariffDatasetRequest(BaseModel):
    """Request payload to persist fetched day-ahead prices as a TARIFF dataset."""

    zone: str = Field(..., min_length=1, max_length=16)
    start_date: date
    end_date: date
    resolution_minutes: Literal[15, 60] = 60
    name: str | None = Field(default=None, min_length=1, max_length=255)
    workspace_id: int | None = Field(default=None, ge=1)


class SaveTariffDatasetResponse(BaseModel):
    """Result of saving a day-ahead price series into the dataset library."""

    dataset: DatasetResponse
    zone: str
    resolution_minutes: int
    native_resolution_minutes: int
    step_count: int
    source: str
    cached: bool
