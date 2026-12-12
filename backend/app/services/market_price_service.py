"""Service layer for day-ahead market prices and tariff dataset import."""

from __future__ import annotations

import asyncio
import csv
import io
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import DatasetCategory, FileType, WorkspaceRole
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.datasets import DatasetResponse
from app.schemas.market_prices import (
    BiddingZoneRead,
    DayAheadPricePoint,
    DayAheadPriceResponse,
    DayAheadPriceSummary,
    SaveTariffDatasetResponse,
)
from app.services import workspace_service
from app.services.library_service import LibraryService
from app.services.market_prices.day_ahead_feed import (
    BIDDING_ZONES,
    DayAheadPriceSeries,
    fetch_day_ahead_prices,
)


def list_bidding_zones() -> list[BiddingZoneRead]:
    """Return metadata for all supported European day-ahead bidding zones."""
    return [
        BiddingZoneRead(
            code=zone.code,
            name=zone.name,
            country=zone.country,
            eic=zone.eic,
            currency=zone.currency,
            default_resolution_minutes=zone.default_resolution_minutes,
        )
        for zone in BIDDING_ZONES.values()
    ]


def _series_to_response(
    series: DayAheadPriceSeries,
    *,
    start_date: date,
    end_date: date,
) -> DayAheadPriceResponse:
    points = [
        DayAheadPricePoint(
            timestamp=ts,
            price_eur_mwh=price_mwh,
            price_eur_kwh=price_kwh,
        )
        for ts, price_mwh, price_kwh in zip(
            series.timestamps,
            series.prices_eur_mwh,
            series.prices_eur_kwh,
            strict=True,
        )
    ]
    summary = DayAheadPriceSummary(
        mean_eur_mwh=series.mean_eur_mwh,
        min_eur_mwh=series.min_eur_mwh,
        max_eur_mwh=series.max_eur_mwh,
        peak_spread_eur_mwh=series.peak_spread_eur_mwh,
        negative_price_steps=series.negative_price_steps,
        step_count=series.step_count,
    )
    return DayAheadPriceResponse(
        zone=series.zone,
        country=series.country,
        currency=series.currency,
        start_date=start_date,
        end_date=end_date,
        resolution_minutes=series.resolution_minutes,
        native_resolution_minutes=series.native_resolution_minutes,
        source=series.source,
        cached=series.cached,
        summary=summary,
        points=points,
    )


def _format_tariff_csv(series: DayAheadPriceSeries) -> bytes:
    """Serialize a day-ahead price series to a clean UTF-8 CSV."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["timestamp", "import_price_eur_kwh", "price_eur_mwh"])
    for ts, price_kwh, price_mwh in zip(
        series.timestamps,
        series.prices_eur_kwh,
        series.prices_eur_mwh,
        strict=True,
    ):
        writer.writerow([ts, f"{price_kwh:.6f}", f"{price_mwh:.4f}"])
    return buffer.getvalue().encode("utf-8")


async def get_day_ahead_prices(
    *,
    zone: str,
    start_date: date,
    end_date: date,
    resolution_minutes: int = 15,
) -> DayAheadPriceResponse:
    """Fetch day-ahead spot prices without blocking the asyncio event loop."""
    series = await asyncio.to_thread(
        fetch_day_ahead_prices,
        zone=zone,
        start_date=start_date,
        end_date=end_date,
        resolution_minutes=resolution_minutes,
    )
    return _series_to_response(series, start_date=start_date, end_date=end_date)


async def save_day_ahead_as_tariff_dataset(
    db: AsyncSession,
    *,
    user: User,
    zone: str,
    start_date: date,
    end_date: date,
    resolution_minutes: int = 60,
    name: str | None = None,
    workspace_id: int | None = None,
) -> SaveTariffDatasetResponse:
    """Fetch day-ahead prices and persist them as a TARIFF CSV dataset."""
    if workspace_id is not None:
        member_result = await db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user.id,
            )
        )
        member = member_result.scalar_one_or_none()
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not a member of the target workspace",
            )
        workspace_service.check_permission(member, WorkspaceRole.MEMBER)

    series = await asyncio.to_thread(
        fetch_day_ahead_prices,
        zone=zone,
        start_date=start_date,
        end_date=end_date,
        resolution_minutes=resolution_minutes,
    )

    csv_bytes = _format_tariff_csv(series)
    start_iso = start_date.isoformat()
    end_iso = end_date.isoformat()
    dataset_name = (
        name.strip()
        if isinstance(name, str) and name.strip()
        else (
            f"Day-Ahead {series.zone} ({start_iso} to {end_iso}, "
            f"{series.resolution_minutes}min)"
        )
    )
    safe_zone = series.zone.lower().replace("-", "_")
    filename = (
        f"day_ahead_{safe_zone}_{start_iso}_{end_iso}_{series.resolution_minutes}m.csv"
    )
    description = (
        f"Day-ahead electricity spot prices for bidding zone {series.zone} "
        f"({start_iso} to {end_iso}) at {series.resolution_minutes}-minute resolution "
        f"(native provider resolution: {series.native_resolution_minutes} min). "
        f"Source: {series.source}."
    )
    extra_metadata = {
        "source": series.source,
        "zone": series.zone,
        "country": series.country,
        "currency": series.currency,
        "resolution_minutes": series.resolution_minutes,
        "native_resolution_minutes": series.native_resolution_minutes,
        "date_range": {"start": start_iso, "end": end_iso},
        "summary": {
            "mean_eur_mwh": series.mean_eur_mwh,
            "min_eur_mwh": series.min_eur_mwh,
            "max_eur_mwh": series.max_eur_mwh,
            "peak_spread_eur_mwh": series.peak_spread_eur_mwh,
            "negative_price_steps": series.negative_price_steps,
            "step_count": series.step_count,
        },
    }

    dataset = await LibraryService.upload_dataset(
        db,
        content=csv_bytes,
        filename=filename,
        name=dataset_name,
        description=description,
        file_type=FileType.CSV,
        category=DatasetCategory.TARIFF,
        tags=[
            "day-ahead",
            series.zone.lower(),
            f"{series.resolution_minutes}min",
            "energy-charts",
        ],
        uploaded_by=user.id,
        workspace_id=workspace_id,
        validate_csv=True,
        extra_metadata=extra_metadata,
    )

    return SaveTariffDatasetResponse(
        dataset=DatasetResponse.model_validate(dataset),
        zone=series.zone,
        resolution_minutes=series.resolution_minutes,
        native_resolution_minutes=series.native_resolution_minutes,
        step_count=series.step_count,
        source=series.source,
        cached=series.cached,
    )
