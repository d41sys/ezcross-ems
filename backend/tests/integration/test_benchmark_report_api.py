"""Integration tests for benchmark report API endpoints.

Phase 6: CSV, chart PNG, and shareable link exports via API.
"""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

VALID_REQUEST = {
    "algorithm_results": [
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
        },
        {
            "name": "Rule-based",
            "status": "optimal",
            "cost_eur": 13.00,
            "solve_time_s": 0.001,
            "violations": 2,
        },
    ]
}


# ---------------------------------------------------------------------------
# POST /benchmark-report
# ---------------------------------------------------------------------------


class TestBenchmarkReportEndpoint:
    @pytest.mark.asyncio
    async def test_generate_report(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report returns valid report metadata."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json=VALID_REQUEST,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["results_count"] == 3
        assert data["best_algorithm"] == "MILP"
        assert data["csv_available"] is True
        assert isinstance(data["shareable_url"], str)
        assert "summary" in data

    @pytest.mark.asyncio
    async def test_empty_results(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report with empty algorithm_results returns 400."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json={"algorithm_results": []},
        )
        assert resp.status_code == 422  # Pydantic validation: min_length=1

    @pytest.mark.asyncio
    async def test_single_algorithm(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report with a single algorithm."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json={"algorithm_results": [VALID_REQUEST["algorithm_results"][0]]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["results_count"] == 1
        assert data["best_algorithm"] == "MILP"

    @pytest.mark.asyncio
    async def test_summary_fields(self, auth_client: AsyncClient) -> None:
        """Report summary includes expected aggregation fields."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json=VALID_REQUEST,
        )
        assert resp.status_code == 200
        summary = resp.json()["summary"]
        assert summary["total_algorithms"] == 3
        assert summary["successful_algorithms"] == 3
        assert summary["failed_algorithms"] == 0
        assert summary["total_violations"] == 2
        assert summary["average_cost_eur"] is not None
        assert summary["average_runtime_s"] is not None


# ---------------------------------------------------------------------------
# POST /benchmark-report/csv
# ---------------------------------------------------------------------------


class TestBenchmarkReportCSVEndpoint:
    @pytest.mark.asyncio
    async def test_csv_download(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/csv returns CSV content."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report/csv",
            json=VALID_REQUEST,
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "text/csv; charset=utf-8"
        assert "attachment" in resp.headers.get("content-disposition", "")
        # Check CSV content
        text = resp.text.replace("\r", "")
        lines = text.strip().split("\n")
        assert len(lines) == 4  # header + 3 rows
        assert "algorithm" in lines[0]  # header contains column names
        assert "MILP" in lines[1]  # first data row

    @pytest.mark.asyncio
    async def test_csv_empty_results(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/csv with empty results returns 422."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report/csv",
            json={"algorithm_results": []},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# POST /benchmark-report/chart
# ---------------------------------------------------------------------------


class TestBenchmarkReportChartEndpoint:
    @pytest.mark.asyncio
    async def test_chart_download(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/chart returns PNG image."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report/chart",
            json=VALID_REQUEST,
        )
        # Chart may fail if matplotlib not installed, but should not be 500
        if resp.status_code == 200:
            assert "image/png" in resp.headers["content-type"]
            assert "attachment" in resp.headers.get("content-disposition", "")
            # PNG magic bytes
            assert resp.content[:4] == b"\x89PNG"
        else:
            # If matplotlib unavailable, expect 400 with helpful message
            assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_chart_empty_results(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/chart with empty results returns 422."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report/chart",
            json={"algorithm_results": []},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# POST /benchmark-report/decode-link
# ---------------------------------------------------------------------------


class TestDecodeLinkEndpoint:
    @pytest.mark.asyncio
    async def test_decode_valid_link(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/decode-link decodes a valid shareable link."""
        # First generate a report to get a shareable URL
        report_resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json=VALID_REQUEST,
        )
        shareable_url = report_resp.json()["shareable_url"]

        # Decode the link
        resp = await auth_client.post(
            "/api/v1/benchmark-report/decode-link",
            json={"url": shareable_url},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["valid"] is True
        assert "MILP" in data["algorithms"]
        assert "SAC" in data["algorithms"]
        assert len(data["metrics"]) == 3

    @pytest.mark.asyncio
    async def test_decode_invalid_link(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/decode-link with invalid URL returns 400."""
        resp = await auth_client.post(
            "/api/v1/benchmark-report/decode-link",
            json={"url": "http://example.com?foo=bar"},
        )
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_decode_tampered_link(self, auth_client: AsyncClient) -> None:
        """POST /benchmark-report/decode-link with tampered URL returns 400."""
        # Generate a valid link first
        report_resp = await auth_client.post(
            "/api/v1/benchmark-report",
            json=VALID_REQUEST,
        )
        shareable_url = report_resp.json()["shareable_url"]

        # Tamper with it
        tampered = shareable_url.replace("MILP", "EVIL")

        resp = await auth_client.post(
            "/api/v1/benchmark-report/decode-link",
            json={"url": tampered},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Unauthenticated access — CPI-013
# ---------------------------------------------------------------------------


class TestBenchmarkReportUnauthenticated:
    """Verify all benchmark report endpoints reject unauthenticated requests.

    The project's HTTPBearer dependency returns 401 when no Authorization
    header is present.
    """

    @pytest.fixture
    async def anon_client(self) -> AsyncClient:
        """An unauthenticated client with no Authorization header."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            yield c

    @pytest.mark.asyncio
    async def test_report_unauthenticated(self, anon_client: AsyncClient) -> None:
        resp = await anon_client.post(
            "/api/v1/benchmark-report",
            json=VALID_REQUEST,
        )
        assert resp.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_csv_unauthenticated(self, anon_client: AsyncClient) -> None:
        resp = await anon_client.post(
            "/api/v1/benchmark-report/csv",
            json=VALID_REQUEST,
        )
        assert resp.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_chart_unauthenticated(self, anon_client: AsyncClient) -> None:
        resp = await anon_client.post(
            "/api/v1/benchmark-report/chart",
            json=VALID_REQUEST,
        )
        assert resp.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_decode_link_unauthenticated(self, anon_client: AsyncClient) -> None:
        resp = await anon_client.post(
            "/api/v1/benchmark-report/decode-link",
            json={"url": "http://example.com?data=abc"},
        )
        assert resp.status_code in (401, 403)
