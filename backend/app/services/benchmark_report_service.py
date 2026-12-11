"""Application service backing the ``/benchmark-report`` export endpoints.

Encapsulates report orchestration, CSV/PNG export packaging, shareable link
decoding, structured error logging, and typed domain exceptions so that
``app.api.v1.endpoints.benchmark_report`` remains a thin HTTP adapter without
broad exception handlers or business logic.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.services.optimization.benchmark_report import (
    BenchmarkReport,
    decode_shareable_link,
    generate_benchmark_report,
)

logger = logging.getLogger(__name__)

ReportGenerator = Callable[[list[dict[str, Any]], str], BenchmarkReport]
LinkDecoder = Callable[[str], dict[str, Any] | None]

_REPORT_OPERATIONAL_ERRORS = (
    RuntimeError,
    OSError,
    TypeError,
    KeyError,
    LookupError,
    ArithmeticError,
)


class BenchmarkReportError(Exception):
    """Base domain error raised by benchmark report service operations."""


class BenchmarkReportValidationError(BenchmarkReportError):
    """Raised when benchmark comparison inputs are invalid."""


class BenchmarkChartUnavailableError(BenchmarkReportError):
    """Raised when a chart PNG cannot be rendered for the supplied inputs."""


class InvalidShareableLinkError(BenchmarkReportError):
    """Raised when a shareable comparison link is malformed or tampered."""


class BenchmarkReportGenerationError(BenchmarkReportError):
    """Raised when report, CSV, or chart generation fails operationally."""


@dataclass(frozen=True, slots=True)
class CsvExportPayload:
    """Prepared CSV export payload returned to the HTTP adapter."""

    content: str
    media_type: str = "text/csv"
    filename: str = "benchmark-report.csv"


@dataclass(frozen=True, slots=True)
class ChartExportPayload:
    """Prepared PNG chart payload returned to the HTTP adapter."""

    content: bytes
    media_type: str = "image/png"
    filename: str = "benchmark-chart.png"


class BenchmarkReportService:
    """Orchestrates benchmark report metadata, CSV, PNG chart, and link decoding."""

    def __init__(
        self,
        *,
        report_generator: ReportGenerator | None = None,
        link_decoder: LinkDecoder | None = None,
    ) -> None:
        self._report_generator: ReportGenerator = (
            report_generator
            if report_generator is not None
            else generate_benchmark_report
        )
        self._link_decoder: LinkDecoder = (
            link_decoder if link_decoder is not None else decode_shareable_link
        )

    def _build_report(
        self,
        algorithm_results: list[dict[str, Any]],
        base_url: str,
        *,
        failure_message: str,
    ) -> BenchmarkReport:
        try:
            return self._report_generator(algorithm_results, base_url)
        except ValueError as exc:
            raise BenchmarkReportValidationError(str(exc)) from exc
        except _REPORT_OPERATIONAL_ERRORS as exc:
            logger.exception("%s", failure_message)
            raise BenchmarkReportGenerationError(failure_message) from exc

    def generate_report_metadata(
        self,
        algorithm_results: list[dict[str, Any]],
        base_url: str,
    ) -> dict[str, Any]:
        """Generate benchmark report metadata (summary, availability, shareable URL)."""
        report = self._build_report(
            algorithm_results,
            base_url,
            failure_message="Benchmark report generation failed",
        )
        return report.to_dict()

    def generate_csv_export(
        self,
        algorithm_results: list[dict[str, Any]],
        base_url: str,
    ) -> CsvExportPayload:
        """Generate downloadable CSV content for benchmark comparison results."""
        report = self._build_report(
            algorithm_results,
            base_url,
            failure_message="CSV generation failed",
        )
        return CsvExportPayload(content=report.csv_content)

    def generate_chart_export(
        self,
        algorithm_results: list[dict[str, Any]],
        base_url: str,
    ) -> ChartExportPayload:
        """Generate downloadable 3-panel PNG chart for benchmark comparison results."""
        report = self._build_report(
            algorithm_results,
            base_url,
            failure_message="Chart generation failed",
        )
        if report.chart_png is None:
            raise BenchmarkChartUnavailableError(
                "Chart generation requires matplotlib and valid numeric data. "
                "Ensure algorithms have non-null cost and runtime values."
            )
        return ChartExportPayload(content=report.chart_png)

    def decode_link(self, url: str) -> dict[str, Any]:
        """Decode and verify integrity of a shareable comparison link."""
        result = self._link_decoder(url)
        if result is None:
            raise InvalidShareableLinkError("Invalid or tampered shareable link")
        return result


def get_benchmark_report_service() -> BenchmarkReportService:
    """FastAPI dependency provider for BenchmarkReportService."""
    return BenchmarkReportService()
