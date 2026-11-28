"""Benchmark report API endpoint for algorithm comparison exports.

Phase 6: Generate CSV, chart PNG, and shareable links from comparison results.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.deps import get_current_user
from app.models.user import User
from app.services.optimization.benchmark_report import (
    decode_shareable_link,
    generate_benchmark_report,
)

router = APIRouter(tags=["benchmark-report"])
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------


class AlgorithmResultInput(BaseModel):
    """Input for a single algorithm result."""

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

    algorithm_results: list[AlgorithmResultInput] = Field(
        ..., min_length=1, description="Algorithm results to include in report"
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

    url: str = Field(..., description="Shareable URL to decode")


class ShareableLinkDecodeResponse(BaseModel):
    """Response with decoded link data."""

    algorithms: list[str]
    metrics: list[dict[str, Any]]
    valid: bool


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
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate a benchmark report from algorithm comparison results.

    Returns report metadata including summary, CSV availability,
    chart availability, and shareable link.

    Use the /benchmark-report/csv and /benchmark-report/chart endpoints
    to download the actual files.
    """
    try:
        results = [r.model_dump() for r in request.algorithm_results]
        report = generate_benchmark_report(results, request.base_url)
        return report.to_dict()
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("Benchmark report generation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Benchmark report generation failed",
        )


@router.post(
    "/benchmark-report/csv",
    status_code=status.HTTP_200_OK,
)
async def generate_csv_endpoint(
    request: BenchmarkReportRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Download benchmark comparison as CSV file.

    Returns a CSV file with all algorithm metrics for spreadsheet analysis.
    """
    try:
        results = [r.model_dump() for r in request.algorithm_results]
        report = generate_benchmark_report(results, request.base_url)
        return Response(
            content=report.csv_content,
            media_type="text/csv",
            headers={
                "Content-Disposition": ("attachment; filename=benchmark-report.csv"),
            },
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("CSV generation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="CSV generation failed",
        )


@router.post(
    "/benchmark-report/chart",
    status_code=status.HTTP_200_OK,
)
async def generate_chart_endpoint(
    request: BenchmarkReportRequest,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Download benchmark comparison as PNG chart.

    Returns a 3-panel bar chart comparing algorithms across cost, runtime,
    and constraint violations.
    """
    try:
        results = [r.model_dump() for r in request.algorithm_results]
        report = generate_benchmark_report(results, request.base_url)

        if report.chart_png is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Chart generation requires matplotlib and valid numeric data. "
                    "Ensure algorithms have non-null cost and runtime values."
                ),
            )

        return Response(
            content=report.chart_png,
            media_type="image/png",
            headers={
                "Content-Disposition": ("attachment; filename=benchmark-chart.png"),
            },
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception:
        logger.exception("Chart generation failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Chart generation failed",
        )


@router.post(
    "/benchmark-report/decode-link",
    response_model=ShareableLinkDecodeResponse,
    status_code=status.HTTP_200_OK,
)
async def decode_shareable_link_endpoint(
    request: ShareableLinkDecodeRequest,
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Decode a shareable comparison link back to its algorithm data.

    Useful for reconstructing comparison views from shared URLs.
    """
    result = decode_shareable_link(request.url)

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or tampered shareable link",
        )

    return result
