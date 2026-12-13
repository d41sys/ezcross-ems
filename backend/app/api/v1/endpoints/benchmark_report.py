"""Benchmark report API endpoint for algorithm comparison exports.

Thin HTTP adapter — report generation, CSV/PNG packaging, link decoding, and
typed error handling live in ``BenchmarkReportService``.
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas._validators import STRICT_REQUEST_CONFIG
from app.services.benchmark_report_service import (
    BenchmarkChartUnavailableError,
    BenchmarkReportError,
    BenchmarkReportGenerationError,
    BenchmarkReportService,
    BenchmarkReportValidationError,
    InvalidShareableLinkError,
)
from app.services.optimization.benchmark_report import (
    decode_shareable_link,
    generate_benchmark_report,
)

router = APIRouter(tags=["benchmark-report"])


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------


class AlgorithmResultInput(BaseModel):
    """Input for a single algorithm result."""

    model_config = STRICT_REQUEST_CONFIG

    name: str = Field(..., description="Algorithm name")
    status: str = Field(default="optimal", description="Solution status")
    cost_eur: float | None = Field(None, description="Total cost in EUR")
    solve_time_s: float | None = Field(None, description="Runtime in seconds")
    violations: int = Field(default=0, description="Constraint violations")
    grid_import_kwh: float | None = Field(None, description="Grid import kWh")
    grid_export_kwh: float | None = Field(None, description="Grid export kWh")
    self_consumption_pct: float | None = Field(None, description="Self-consumption %")
    self_sufficiency_pct: float | None = Field(None, description="Self-sufficiency %")
    peak_import_kw: float | None = Field(None, description="Peak import kW")
    rank: int | None = Field(None, description="Rank by cost")


class BenchmarkReportRequest(BaseModel):
    """Request for benchmark report generation."""

    model_config = STRICT_REQUEST_CONFIG

    algorithm_results: list[AlgorithmResultInput] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Algorithm results to include in report",
    )
    base_url: str = Field(
        default="/experiments/compare",
        description="Base URL for shareable link",
    )


class BenchmarkReportResponse(BaseModel):
    """Response with report metadata (no binary data)."""

    summary: dict[str, Any]
    results_count: int
    best_algorithm: str | None
    shareable_url: str
    csv_available: bool
    chart_available: bool


class ShareableLinkDecodeRequest(BaseModel):
    """Request to decode a shareable comparison link."""

    model_config = STRICT_REQUEST_CONFIG

    url: str = Field(
        ...,
        min_length=1,
        max_length=8_192,
        description="Shareable URL to decode",
    )


class ShareableLinkDecodeResponse(BaseModel):
    """Response with decoded link data."""

    algorithms: list[str]
    metrics: list[dict[str, Any]]
    valid: bool


# ---------------------------------------------------------------------------
# Dependency & error translation
# ---------------------------------------------------------------------------


def _get_service() -> BenchmarkReportService:
    """Resolve BenchmarkReportService using module-level generator/decoder hooks."""
    return BenchmarkReportService(
        report_generator=generate_benchmark_report,
        link_decoder=decode_shareable_link,
    )


def _raise_http_error(exc: BenchmarkReportError) -> NoReturn:
    """Translate typed benchmark report domain exceptions into HTTPExceptions."""
    if isinstance(
        exc,
        (
            BenchmarkReportValidationError,
            BenchmarkChartUnavailableError,
            InvalidShareableLinkError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if isinstance(exc, BenchmarkReportGenerationError):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Benchmark report request failed",
    ) from exc


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post(
    "/benchmark-report",
    response_model=BenchmarkReportResponse,
    status_code=status.HTTP_200_OK,
)
async def generate_report_endpoint(
    request: BenchmarkReportRequest,
    service: BenchmarkReportService = Depends(_get_service),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate a benchmark report from algorithm comparison results."""
    results = [r.model_dump() for r in request.algorithm_results]
    try:
        return service.generate_report_metadata(results, request.base_url)
    except BenchmarkReportError as exc:
        _raise_http_error(exc)


@router.post(
    "/benchmark-report/csv",
    status_code=status.HTTP_200_OK,
)
async def generate_csv_endpoint(
    request: BenchmarkReportRequest,
    service: BenchmarkReportService = Depends(_get_service),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Download benchmark comparison as CSV file."""
    results = [r.model_dump() for r in request.algorithm_results]
    try:
        payload = service.generate_csv_export(results, request.base_url)
    except BenchmarkReportError as exc:
        _raise_http_error(exc)

    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers={
            "Content-Disposition": f"attachment; filename={payload.filename}",
        },
    )


@router.post(
    "/benchmark-report/chart",
    status_code=status.HTTP_200_OK,
)
async def generate_chart_endpoint(
    request: BenchmarkReportRequest,
    service: BenchmarkReportService = Depends(_get_service),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Download benchmark comparison as PNG chart."""
    results = [r.model_dump() for r in request.algorithm_results]
    try:
        payload = service.generate_chart_export(results, request.base_url)
    except BenchmarkReportError as exc:
        _raise_http_error(exc)

    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers={
            "Content-Disposition": f"attachment; filename={payload.filename}",
        },
    )


@router.post(
    "/benchmark-report/decode-link",
    response_model=ShareableLinkDecodeResponse,
    status_code=status.HTTP_200_OK,
)
async def decode_shareable_link_endpoint(
    request: ShareableLinkDecodeRequest,
    service: BenchmarkReportService = Depends(_get_service),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Decode a shareable comparison link back to its algorithm data."""
    try:
        return service.decode_link(request.url)
    except BenchmarkReportError as exc:
        _raise_http_error(exc)
