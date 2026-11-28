"""Tests for benchmark report generator.

Phase 6: CSV, chart PNG, shareable links from algorithm comparison results.
"""

import pytest

from app.services.optimization.benchmark_report import (
    CSV_COLUMNS,
    BenchmarkReport,
    BenchmarkResult,
    decode_shareable_link,
    generate_benchmark_report,
    generate_chart_png,
    generate_csv,
    generate_shareable_link,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SAMPLE_RESULTS: list[dict[str, object]] = [
    {
        "name": "MILP",
        "status": "optimal",
        "cost_eur": 10.50,
        "solve_time_s": 2.34,
        "violations": 0,
        "grid_import_kwh": 20.0,
        "grid_export_kwh": 5.0,
        "self_consumption_pct": 80.0,
        "self_sufficiency_pct": 60.0,
        "peak_import_kw": 3.0,
        "rank": 1,
    },
    {
        "name": "SAC",
        "status": "optimal",
        "cost_eur": 11.20,
        "solve_time_s": 0.05,
        "violations": 0,
        "grid_import_kwh": 22.0,
        "grid_export_kwh": 4.0,
        "self_consumption_pct": 75.0,
        "self_sufficiency_pct": 55.0,
        "peak_import_kw": 3.2,
        "rank": 2,
    },
    {
        "name": "Rule-based",
        "status": "optimal",
        "cost_eur": 13.00,
        "solve_time_s": 0.001,
        "violations": 2,
        "grid_import_kwh": 28.0,
        "grid_export_kwh": 2.0,
        "self_consumption_pct": 60.0,
        "self_sufficiency_pct": 40.0,
        "peak_import_kw": 4.0,
        "rank": 3,
    },
]


def _to_benchmark_results(
    data: list[dict[str, object]],
) -> list[BenchmarkResult]:
    """Convert raw dicts to BenchmarkResult objects."""
    return [
        BenchmarkResult(
            algorithm=r["name"],  # type: ignore[arg-type]
            status=r["status"],  # type: ignore[arg-type]
            cost_eur=r.get("cost_eur"),  # type: ignore[arg-type]
            solve_time_s=r.get("solve_time_s"),  # type: ignore[arg-type]
            violations=r.get("violations", 0),  # type: ignore[arg-type]
            grid_import_kwh=r.get("grid_import_kwh"),  # type: ignore[arg-type]
            grid_export_kwh=r.get("grid_export_kwh"),  # type: ignore[arg-type]
            self_consumption_pct=r.get("self_consumption_pct"),  # type: ignore[arg-type]
            self_sufficiency_pct=r.get("self_sufficiency_pct"),  # type: ignore[arg-type]
            peak_import_kw=r.get("peak_import_kw"),  # type: ignore[arg-type]
            rank=r.get("rank"),  # type: ignore[arg-type]
        )
        for r in data
    ]


# ---------------------------------------------------------------------------
# BenchmarkResult tests
# ---------------------------------------------------------------------------


class TestBenchmarkResult:
    def test_to_dict_roundtrip(self) -> None:
        """BenchmarkResult.to_dict includes all expected keys."""
        r = BenchmarkResult(
            algorithm="SAC",
            status="optimal",
            cost_eur=11.20,
            solve_time_s=0.05,
            violations=0,
        )
        d = r.to_dict()
        assert d["algorithm"] == "SAC"
        assert d["cost_eur"] == 11.20
        assert d["solve_time_s"] == 0.05
        assert d["violations"] == 0
        assert "metadata" not in d  # metadata excluded from to_dict

    def test_frozen_dataclass(self) -> None:
        """BenchmarkResult is immutable."""
        r = BenchmarkResult(
            algorithm="X",
            status="ok",
            cost_eur=1.0,
            solve_time_s=0.1,
            violations=0,
        )
        with pytest.raises(AttributeError):
            r.algorithm = "Y"  # type: ignore[misc]

    def test_defaults(self) -> None:
        """Optional fields default to None/0."""
        r = BenchmarkResult(
            algorithm="X",
            status="ok",
            cost_eur=None,
            solve_time_s=None,
            violations=0,
        )
        assert r.grid_import_kwh is None
        assert r.self_consumption_pct is None
        assert r.rank is None


# ---------------------------------------------------------------------------
# CSV generation tests
# ---------------------------------------------------------------------------


class TestCSVGeneration:
    def test_csv_header_columns(self) -> None:
        """CSV output contains the correct header columns."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        csv = generate_csv(results)
        lines = csv.strip().replace("\r", "").split("\n")
        header = lines[0].split(",")
        assert header == CSV_COLUMNS

    def test_csv_row_count(self) -> None:
        """CSV has one header row plus one row per result."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        csv = generate_csv(results)
        lines = csv.strip().replace("\r", "").split("\n")
        assert len(lines) == len(SAMPLE_RESULTS) + 1

    def test_csv_values_present(self) -> None:
        """CSV rows contain expected algorithm names."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        csv = generate_csv(results)
        assert "MILP" in csv
        assert "SAC" in csv
        assert "Rule-based" in csv

    def test_csv_empty_results(self) -> None:
        """CSV with empty results produces only header."""
        csv = generate_csv([])
        lines = csv.strip().replace("\r", "").split("\n")
        assert len(lines) == 1  # header only

    def test_csv_none_optional_fields(self) -> None:
        """CSV handles None optional fields gracefully."""
        r = [
            BenchmarkResult(
                algorithm="X",
                status="optimal",
                cost_eur=5.0,
                solve_time_s=None,
                violations=0,
            )
        ]
        csv = generate_csv(r)
        assert "X" in csv
        # The row should parse without errors
        lines = csv.strip().replace("\r", "").split("\n")
        assert len(lines) == 2


# ---------------------------------------------------------------------------
# Chart generation tests
# ---------------------------------------------------------------------------


class TestChartGeneration:
    def test_chart_returns_bytes(self) -> None:
        """generate_chart_png returns PNG bytes when matplotlib is available."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        chart = generate_chart_png(results)
        # Chart may be None if matplotlib is not installed in test env
        if chart is not None:
            assert isinstance(chart, bytes)
            # PNG magic bytes
            assert chart[:4] == b"\x89PNG"

    def test_chart_empty_results(self) -> None:
        """generate_chart_png returns None for empty results."""
        assert generate_chart_png([]) is None

    def test_chart_all_errors(self) -> None:
        """generate_chart_png returns None when all results are errors."""
        r = [
            BenchmarkResult(
                algorithm="X",
                status="error",
                cost_eur=None,
                solve_time_s=None,
                violations=0,
            )
        ]
        assert generate_chart_png(r) is None

    def test_chart_single_result(self) -> None:
        """generate_chart_png handles a single result."""
        r = [
            BenchmarkResult(
                algorithm="SAC",
                status="optimal",
                cost_eur=10.0,
                solve_time_s=0.05,
                violations=0,
            )
        ]
        chart = generate_chart_png(r)
        if chart is not None:
            assert chart[:4] == b"\x89PNG"


# ---------------------------------------------------------------------------
# Shareable link tests
# ---------------------------------------------------------------------------


class TestShareableLink:
    def test_encode_decode_roundtrip(self) -> None:
        """Shareable link can be decoded back to original data."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        url = generate_shareable_link(results)
        decoded = decode_shareable_link(url)
        assert decoded is not None
        assert decoded["valid"] is True
        assert "MILP" in decoded["algorithms"]
        assert "SAC" in decoded["algorithms"]
        assert "Rule-based" in decoded["algorithms"]

    def test_integrity_signature(self) -> None:
        """Shareable link includes an integrity signature."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        url = generate_shareable_link(results)
        assert "sig=" in url

    def test_tampered_link_detected(self) -> None:
        """Tampered shareable link is rejected."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        url = generate_shareable_link(results)
        # Tamper with the URL
        tampered = url.replace("MILP", "EVIL")
        decoded = decode_shareable_link(tampered)
        assert decoded is None

    def test_invalid_url_returns_none(self) -> None:
        """Invalid URL returns None."""
        assert decode_shareable_link("not-a-url") is None

    def test_missing_params_returns_none(self) -> None:
        """URL without required params returns None."""
        assert decode_shareable_link("http://example.com?foo=bar") is None

    def test_custom_base_url(self) -> None:
        """Shareable link uses the provided base URL."""
        results = _to_benchmark_results(SAMPLE_RESULTS[:1])
        url = generate_shareable_link(results, base_url="/custom/path")
        assert url.startswith("/custom/path?")

    def test_metrics_compact_json(self) -> None:
        """Shareable link encodes metrics as compact JSON."""
        results = _to_benchmark_results(SAMPLE_RESULTS)
        url = generate_shareable_link(results)
        decoded = decode_shareable_link(url)
        assert decoded is not None
        for m in decoded["metrics"]:
            assert "a" in m  # algorithm key


# ---------------------------------------------------------------------------
# generate_benchmark_report tests
# ---------------------------------------------------------------------------


class TestGenerateBenchmarkReport:
    def test_full_report(self) -> None:
        """generate_benchmark_report produces a complete BenchmarkReport."""
        report = generate_benchmark_report(SAMPLE_RESULTS)
        assert isinstance(report, BenchmarkReport)
        assert report.results_count == 3
        assert report.best_algorithm == "MILP"  # lowest cost
        assert report.csv_content  # non-empty
        assert report.shareable_url
        assert "MILP" in report.shareable_url

    def test_report_summary(self) -> None:
        """Report summary contains expected aggregation fields."""
        report = generate_benchmark_report(SAMPLE_RESULTS)
        s = report.summary
        assert s["total_algorithms"] == 3
        assert s["successful_algorithms"] == 3
        assert s["failed_algorithms"] == 0
        assert s["best_algorithm"] == "MILP"
        assert s["total_violations"] == 2  # 0 + 0 + 2
        assert s["average_cost_eur"] is not None
        assert s["average_runtime_s"] is not None

    def test_report_to_dict(self) -> None:
        """BenchmarkReport.to_dict excludes binary chart data."""
        report = generate_benchmark_report(SAMPLE_RESULTS)
        d = report.to_dict()
        assert "summary" in d
        assert "results_count" in d
        assert "best_algorithm" in d
        assert "shareable_url" in d
        assert "csv_available" in d
        assert "chart_available" in d

    def test_empty_results_raises(self) -> None:
        """generate_benchmark_report raises ValueError on empty input."""
        with pytest.raises(ValueError, match="No comparison results"):
            generate_benchmark_report([])

    def test_with_error_results(self) -> None:
        """Report handles mix of successful and error results."""
        data = SAMPLE_RESULTS + [
            {
                "name": "QMIX",
                "status": "error",
                "cost_eur": None,
                "solve_time_s": None,
                "violations": 0,
            }
        ]
        report = generate_benchmark_report(data)
        assert report.results_count == 4
        assert report.summary["failed_algorithms"] == 1
        assert report.summary["successful_algorithms"] == 3
        assert report.best_algorithm == "MILP"

    def test_all_error_results(self) -> None:
        """Report handles all-error results."""
        data = [
            {
                "name": "X",
                "status": "error",
                "cost_eur": None,
                "solve_time_s": None,
                "violations": 0,
            },
            {
                "name": "Y",
                "status": "error",
                "cost_eur": None,
                "solve_time_s": None,
                "violations": 0,
            },
        ]
        report = generate_benchmark_report(data)
        assert report.best_algorithm is None
        assert report.summary["average_cost_eur"] is None

    def test_name_or_algorithm_key(self) -> None:
        """Report accepts both 'name' and 'algorithm' keys."""
        data = [
            {
                "algorithm": "MILP",
                "status": "optimal",
                "cost_eur": 5.0,
                "solve_time_s": 1.0,
                "violations": 0,
            }
        ]
        report = generate_benchmark_report(data)
        assert report.best_algorithm == "MILP"

    def test_dict_input_conversion(self) -> None:
        """Report correctly converts dict input to BenchmarkResult objects."""
        report = generate_benchmark_report(SAMPLE_RESULTS)
        assert report.results_count == len(SAMPLE_RESULTS)
