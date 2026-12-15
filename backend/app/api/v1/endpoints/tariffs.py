"""Authenticated HTTP endpoints for structured tariff profiles and billing."""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.tariffs import (
    TariffBillCompareRequest,
    TariffBillCompareResult,
    TariffBillEvaluateRequest,
    TariffBillResult,
    TariffCountry,
    TariffCsvImportRequest,
    TariffCsvImportResponse,
    TariffProfileCreate,
    TariffProfileRead,
    TariffProfileUpdate,
)
from app.services import tariff_service
from app.services.tariff_service import TariffServiceError

router = APIRouter(prefix="/tariffs", tags=["tariffs"])

_MAX_CSV_BYTES = 10 * 1024 * 1024  # 10 MiB


def _raise_http(exc: TariffServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("", response_model=list[TariffProfileRead])
async def list_tariffs(
    workspace_id: int | None = Query(default=None, gt=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[TariffProfileRead]:
    try:
        items = await tariff_service.list_tariffs(
            db, user=current_user, workspace_id=workspace_id
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
    return [TariffProfileRead.model_validate(item) for item in items]


@router.post("", response_model=TariffProfileRead, status_code=status.HTTP_201_CREATED)
async def create_tariff(
    payload: TariffProfileCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffProfileRead:
    try:
        tariff = await tariff_service.create_tariff(
            db, user=current_user, payload=payload
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
    return TariffProfileRead.model_validate(tariff)


@router.post(
    "/import-csv",
    response_model=TariffCsvImportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_tariff_csv(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffCsvImportResponse:
    """Import a CSV price strip via multipart form upload or JSON body."""
    content_type = request.headers.get("content-type", "").lower()

    if "multipart/form-data" in content_type:
        form = await request.form()
        raw_file = form.get("file")
        csv_text: str | None = None
        if isinstance(raw_file, StarletteUploadFile):
            raw_bytes = await raw_file.read(_MAX_CSV_BYTES + 1)
            if len(raw_bytes) > _MAX_CSV_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="CSV file exceeds maximum size of 10 MiB",
                )
            try:
                csv_text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="CSV file must be valid UTF-8 text",
                ) from exc
        else:
            raw_csv = form.get("csv_content")
            if isinstance(raw_csv, str):
                csv_text = raw_csv

        if not csv_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Multipart request must include a 'file' upload or 'csv_content' field",
            )

        raw_ws = form.get("workspace_id")
        try:
            parsed_req = TariffCsvImportRequest(
                name=str(form.get("name", "")),
                country=cast(TariffCountry, str(form.get("country", "NL")).upper()),
                csv_content=csv_text,
                demand_charge_eur_per_kw=float(
                    str(form.get("demand_charge_eur_per_kw", "0.0"))
                ),
                fixed_monthly_eur=float(str(form.get("fixed_monthly_eur", "0.0"))),
                feed_in_eur_per_kwh=float(str(form.get("feed_in_eur_per_kwh", "0.07"))),
                workspace_id=int(str(raw_ws)) if raw_ws else None,
            )
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
    else:
        try:
            body = await request.json()
            parsed_req = TariffCsvImportRequest.model_validate(body)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    try:
        return await tariff_service.import_price_strip_csv(
            db,
            user=current_user,
            name=parsed_req.name,
            country=parsed_req.country,
            csv_content=parsed_req.csv_content,
            demand_charge_eur_per_kw=parsed_req.demand_charge_eur_per_kw,
            fixed_monthly_eur=parsed_req.fixed_monthly_eur,
            feed_in_eur_per_kwh=parsed_req.feed_in_eur_per_kwh,
            workspace_id=parsed_req.workspace_id,
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc


@router.get("/{tariff_id}", response_model=TariffProfileRead)
async def get_tariff(
    tariff_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffProfileRead:
    try:
        tariff = await tariff_service.get_tariff(
            db, user=current_user, tariff_id=tariff_id
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
    return TariffProfileRead.model_validate(tariff)


@router.patch("/{tariff_id}", response_model=TariffProfileRead)
async def update_tariff(
    tariff_id: int,
    payload: TariffProfileUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffProfileRead:
    try:
        tariff = await tariff_service.update_tariff(
            db, user=current_user, tariff_id=tariff_id, payload=payload
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
    return TariffProfileRead.model_validate(tariff)


@router.delete("/{tariff_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tariff(
    tariff_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    try:
        await tariff_service.delete_tariff(db, user=current_user, tariff_id=tariff_id)
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{tariff_id}/evaluate", response_model=TariffBillResult)
async def evaluate_tariff_bill(
    tariff_id: int,
    payload: TariffBillEvaluateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffBillResult:
    try:
        return await tariff_service.evaluate_tariff_bill(
            db,
            user=current_user,
            tariff_id=tariff_id,
            import_kw=payload.import_kw,
            export_kw=payload.export_kw,
            dt_hours=payload.dt_hours,
            month_indices=payload.month_indices,
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc


@router.post("/{tariff_id}/compare", response_model=TariffBillCompareResult)
async def compare_tariff_bill(
    tariff_id: int,
    payload: TariffBillCompareRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TariffBillCompareResult:
    try:
        return await tariff_service.compare_baseline_vs_controlled_bill(
            db,
            user=current_user,
            tariff_id=tariff_id,
            baseline_import_kw=payload.baseline_import_kw,
            controlled_import_kw=payload.controlled_import_kw,
            baseline_export_kw=payload.baseline_export_kw,
            controlled_export_kw=payload.controlled_export_kw,
            dt_hours=payload.dt_hours,
            month_indices=payload.month_indices,
        )
    except TariffServiceError as exc:
        raise _raise_http(exc) from exc
