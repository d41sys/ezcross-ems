"""Security, finiteness, streaming upload OOM guard, and pagination tests (R7-8)."""

from __future__ import annotations

import json
import urllib.parse
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError

from app.api.v1.endpoints import library as library_endpoint
from app.api.v1.endpoints.algorithm_ranking import AlgorithmMetrics, RankingRequest
from app.api.v1.endpoints.benchmark_report import AlgorithmResultInput
from app.api.v1.endpoints.pareto import AlgorithmResult, ParetoRequest
from app.models.enums import DatasetCategory, FileType, ReferenceType, WorkspaceRole
from app.schemas.config import ConfigParameterUpdate, ScopedParameters
from app.services.library_service import UPLOAD_CHUNK_SIZE, read_bounded_upload
from app.services.optimization.benchmark_report import (
    MAX_SHAREABLE_LINK_LENGTH,
    BenchmarkResult,
    decode_shareable_link,
    generate_shareable_link,
)


def _signed_shareable_link() -> str:
    return generate_shareable_link(
        [
            BenchmarkResult(
                algorithm="milp",
                status="optimal",
                cost_eur=42.5,
                solve_time_s=0.12,
                violations=0,
            ),
            BenchmarkResult(
                algorithm="rule_based",
                status="feasible",
                cost_eur=50.0,
                solve_time_s=0.01,
                violations=0,
            ),
        ]
    )


def _strip_sig(url: str, *, empty_sig: bool = False) -> str:
    parsed = urllib.parse.urlparse(url)
    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if empty_sig:
        params["sig"] = [""]
    else:
        params.pop("sig", None)
    new_query = urllib.parse.urlencode(params, doseq=True)
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


class _ChunkedMockUploadFile:
    """Minimal UploadFile-like reader tracking exact chunked read() calls."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        filename: str = "stream.csv",
    ) -> None:
        self._chunks = list(chunks)
        self.filename = filename
        self.read_calls: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_calls.append(size)
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


# ---------------------------------------------------------------------------
# 1. Shareable link mandatory &sig= and URL length guards
# ---------------------------------------------------------------------------


def test_decode_shareable_link_requires_signature_and_bounds_length() -> None:
    signed = _signed_shareable_link()
    decoded = decode_shareable_link(signed)
    assert decoded is not None
    assert decoded["valid"] is True
    assert decoded["algorithms"] == ["milp", "rule_based"]

    # Missing &sig= and empty &sig= must both be rejected
    assert decode_shareable_link(_strip_sig(signed, empty_sig=False)) is None
    assert decode_shareable_link(_strip_sig(signed, empty_sig=True)) is None

    # Oversized URL must be rejected before parsing
    oversized = signed + "&pad=" + ("a" * (MAX_SHAREABLE_LINK_LENGTH + 1))
    assert len(oversized) > MAX_SHAREABLE_LINK_LENGTH
    assert decode_shareable_link(oversized) is None


@pytest.mark.asyncio
async def test_decode_shareable_link_endpoint_rejects_missing_sig_and_oversized_url(
    auth_client: AsyncClient,
) -> None:
    signed = _signed_shareable_link()

    ok_resp = await auth_client.post(
        "/api/v1/benchmark-report/decode-link",
        json={"url": signed},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["valid"] is True

    missing_sig_resp = await auth_client.post(
        "/api/v1/benchmark-report/decode-link",
        json={"url": _strip_sig(signed, empty_sig=False)},
    )
    assert missing_sig_resp.status_code == 400

    empty_sig_resp = await auth_client.post(
        "/api/v1/benchmark-report/decode-link",
        json={"url": _strip_sig(signed, empty_sig=True)},
    )
    assert empty_sig_resp.status_code == 400

    oversized_resp = await auth_client.post(
        "/api/v1/benchmark-report/decode-link",
        json={"url": "https://example.com/?" + ("x" * (MAX_SHAREABLE_LINK_LENGTH + 1))},
    )
    assert oversized_resp.status_code == 422


# ---------------------------------------------------------------------------
# 2. Finite-input (allow_inf_nan=False) and DoS array caps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        {"nested": [1.0, float("nan")]},
        [1, {"deep": float("inf")}],
    ],
)
def test_config_schemas_reject_non_finite_values(bad_value: object) -> None:
    with pytest.raises(ValidationError):
        ConfigParameterUpdate(value_json=bad_value)

    with pytest.raises(ValidationError):
        ScopedParameters(parameters={"k": bad_value})


def test_config_schemas_accept_finite_values() -> None:
    update = ConfigParameterUpdate(
        value_json={"nested": [1.0, 2, True, "ok", None]},
        scope="workspace",
        scope_id=3,
    )
    assert update.scope_id == 3

    scoped = ScopedParameters(parameters={"efficiency": 0.95, "tags": ["a", "b"]})
    assert scoped.parameters["efficiency"] == 0.95


def test_analytics_schemas_reject_non_finite_python_floats() -> None:
    """Direct Pydantic boundary rejects float('nan')/float('inf') including nested metadata."""
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            AlgorithmResult(algorithm="a", objectives={"cost_eur": bad})
        with pytest.raises(ValidationError):
            AlgorithmResult(
                algorithm="a",
                objectives={"cost_eur": 1.0},
                metadata={"nested": [bad]},
            )
        with pytest.raises(ValidationError):
            AlgorithmMetrics(algorithm="a", cost_eur=bad)
        with pytest.raises(ValidationError):
            RankingRequest(
                algorithm_results=[AlgorithmMetrics(algorithm="a", cost_eur=1.0)],
                custom_explainability={"a": bad},
            )
        with pytest.raises(ValidationError):
            AlgorithmResultInput(name="a", cost_eur=bad)

    with pytest.raises(ValidationError):
        ParetoRequest(
            algorithm_results=[
                AlgorithmResult(algorithm="a", objectives={"cost_eur": 1.0}),
                AlgorithmResult(
                    algorithm="b",
                    objectives={"cost_eur": 2.0},
                    metadata={"deep": {"v": float("nan")}},
                ),
            ]
        )


@pytest.mark.asyncio
async def test_pareto_endpoint_rejects_non_finite_and_oversized_inputs(
    auth_client: AsyncClient,
) -> None:
    # Non-finite string float in objectives -> 422
    nan_obj_resp = await auth_client.post(
        "/api/v1/pareto-frontier",
        json={
            "algorithm_results": [
                {"algorithm": "a", "objectives": {"cost_eur": "NaN"}},
                {"algorithm": "b", "objectives": {"cost_eur": 10.0}},
            ]
        },
    )
    assert nan_obj_resp.status_code == 422

    # Positive/negative infinity string in objectives -> 422
    inf_obj_resp = await auth_client.post(
        "/api/v1/pareto-frontier",
        json={
            "algorithm_results": [
                {"algorithm": "a", "objectives": {"cost_eur": "Infinity"}},
                {"algorithm": "b", "objectives": {"cost_eur": 10.0}},
            ]
        },
    )
    assert inf_obj_resp.status_code == 422

    # > 100 algorithms -> 422
    too_many_algos = [
        {"algorithm": f"algo_{i}", "objectives": {"cost_eur": float(i)}}
        for i in range(101)
    ]
    too_many_algos_resp = await auth_client.post(
        "/api/v1/pareto-frontier",
        json={"algorithm_results": too_many_algos},
    )
    assert too_many_algos_resp.status_code == 422

    # > 20 objectives -> 422
    too_many_objectives = {f"obj_{i}": float(i) for i in range(21)}
    too_many_obj_resp = await auth_client.post(
        "/api/v1/pareto-frontier",
        json={
            "algorithm_results": [
                {"algorithm": "a", "objectives": too_many_objectives},
                {"algorithm": "b", "objectives": {"obj_0": 1.0}},
            ],
            "objectives": [f"obj_{i}" for i in range(21)],
        },
    )
    assert too_many_obj_resp.status_code == 422


@pytest.mark.asyncio
async def test_algorithm_ranking_and_benchmark_report_reject_nan_and_oversized_arrays(
    auth_client: AsyncClient,
) -> None:
    # Algorithm ranking: NaN cost_eur -> 422
    ranking_nan = await auth_client.post(
        "/api/v1/algorithm-ranking",
        json={"algorithm_results": [{"algorithm": "milp", "cost_eur": "NaN"}]},
    )
    assert ranking_nan.status_code == 422

    # Algorithm ranking: > 100 algorithms -> 422
    ranking_oversized = await auth_client.post(
        "/api/v1/algorithm-ranking",
        json={
            "algorithm_results": [
                {"algorithm": f"a_{i}", "cost_eur": 10.0} for i in range(101)
            ]
        },
    )
    assert ranking_oversized.status_code == 422

    # Algorithm ranking: > 100 custom_explainability entries -> 422
    ranking_explain_oversized = await auth_client.post(
        "/api/v1/algorithm-ranking",
        json={
            "algorithm_results": [{"algorithm": "a_0", "cost_eur": 10.0}],
            "custom_explainability": {f"a_{i}": 0.5 for i in range(101)},
        },
    )
    assert ranking_explain_oversized.status_code == 422

    # Benchmark report: Infinity cost_eur -> 422
    report_inf = await auth_client.post(
        "/api/v1/benchmark-report",
        json={"algorithm_results": [{"name": "milp", "cost_eur": "Infinity"}]},
    )
    assert report_inf.status_code == 422

    # Benchmark report: > 100 algorithms -> 422
    report_oversized = await auth_client.post(
        "/api/v1/benchmark-report",
        json={
            "algorithm_results": [
                {"name": f"a_{i}", "cost_eur": 10.0} for i in range(101)
            ]
        },
    )
    assert report_oversized.status_code == 422


@pytest.mark.asyncio
async def test_confidence_intervals_rejects_oversized_seeds_and_nan(
    auth_client: AsyncClient,
) -> None:
    base_inputs = {
        "environment_id": 1,
        "horizon_hours": 4,
        "pv_forecast_p50": [0.0, 0.5, 1.0, 0.2],
        "demand_forecast": [1.0, 2.0, 1.5, 1.0],
        "assets": [],
        "tariffs": {
            "import_prices": [0.20, 0.25, 0.30, 0.15],
            "export_prices": [0.05, 0.05, 0.05, 0.05],
        },
    }

    # > 10 seeds -> 422
    oversized_seeds = await auth_client.post(
        "/api/v1/confidence-intervals",
        json={
            "inputs": base_inputs,
            "algorithm_name": "sac",
            "n_runs": 3,
            "seeds": list(range(11)),
        },
    )
    assert oversized_seeds.status_code == 422
    assert any(
        err.get("loc") == ["body", "seeds"] for err in oversized_seeds.json()["detail"]
    )

    # NaN in demand_forecast -> 422
    nan_ci = await auth_client.post(
        "/api/v1/confidence-intervals",
        json={
            "inputs": {**base_inputs, "demand_forecast": [1.0, "NaN", 1.5, 1.0]},
            "algorithm_name": "sac",
            "n_runs": 2,
        },
    )
    assert nan_ci.status_code == 422
    assert any(
        "demand_forecast" in err.get("loc", []) for err in nan_ci.json()["detail"]
    )


def _parse_strict_json(raw_text: str) -> Any:
    def _reject_constant(token: str) -> None:
        raise AssertionError(f"Non-standard JSON constant {token!r} in response body")

    return json.loads(raw_text, parse_constant=_reject_constant)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "raw_body", "expected_token"),
    [
        (
            "PATCH",
            "/api/v1/config/test.param",
            '{"value_json": NaN}',
            "NaN",
        ),
        (
            "PATCH",
            "/api/v1/config/test.param",
            '{"value_json": {"nested": [1.0, Infinity, -Infinity]}}',
            "Infinity",
        ),
        (
            "POST",
            "/api/v1/pareto-frontier",
            (
                '{"algorithm_results": ['
                '{"algorithm": "a", "objectives": {"cost_eur": NaN}}, '
                '{"algorithm": "b", "objectives": {"cost_eur": 10.0}}'
                "]}"
            ),
            "NaN",
        ),
        (
            "POST",
            "/api/v1/pareto-frontier",
            (
                '{"algorithm_results": ['
                '{"algorithm": "a", "objectives": {"cost_eur": -Infinity}}, '
                '{"algorithm": "b", "objectives": {"cost_eur": 10.0}}'
                "]}"
            ),
            "-Infinity",
        ),
        (
            "POST",
            "/api/v1/pareto-frontier",
            (
                '{"algorithm_results": ['
                '{"algorithm": "a", "objectives": {"cost_eur": 1.0}, '
                '"metadata": {"nested": {"limit": Infinity}}}, '
                '{"algorithm": "b", "objectives": {"cost_eur": 10.0}}'
                "]}"
            ),
            "Infinity",
        ),
        (
            "POST",
            "/api/v1/algorithm-ranking",
            '{"algorithm_results": [{"algorithm": "milp", "cost_eur": NaN}]}',
            "NaN",
        ),
        (
            "POST",
            "/api/v1/algorithm-ranking",
            '{"algorithm_results": [{"algorithm": "milp", "cost_eur": Infinity}]}',
            "Infinity",
        ),
        (
            "POST",
            "/api/v1/benchmark-report",
            '{"algorithm_results": [{"name": "milp", "cost_eur": NaN}]}',
            "NaN",
        ),
        (
            "POST",
            "/api/v1/benchmark-report",
            '{"algorithm_results": [{"name": "milp", "cost_eur": -Infinity}]}',
            "-Infinity",
        ),
    ],
)
async def test_raw_unquoted_non_finite_json_returns_422_not_500(
    auth_client: AsyncClient,
    method: str,
    path: str,
    raw_body: str,
    expected_token: str,
) -> None:
    """Raw JSON NaN/Infinity must serialize to a valid 422 response instead of crashing 500."""
    resp = await auth_client.request(
        method,
        path,
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422, (
        f"{method} {path} returned {resp.status_code}: {resp.text}"
    )
    payload = _parse_strict_json(resp.text)
    assert isinstance(payload.get("detail"), list)
    assert len(payload["detail"]) >= 1
    assert expected_token in json.dumps(payload["detail"])


# ---------------------------------------------------------------------------
# 3. Streaming upload OOM guard (chunked abort on 413)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_bounded_upload_streams_and_aborts_early() -> None:
    chunk = b"x" * UPLOAD_CHUNK_SIZE
    # 5 chunks (320 KiB), cap at 128 KiB -> must abort on 3rd read and never touch 4th/5th
    mock_file = _ChunkedMockUploadFile([chunk, chunk, chunk, chunk, chunk])
    with pytest.raises(HTTPException) as exc_info:
        await read_bounded_upload(
            mock_file,  # type: ignore[arg-type]
            max_bytes=2 * UPLOAD_CHUNK_SIZE,
            chunk_size=UPLOAD_CHUNK_SIZE,
        )

    assert exc_info.value.status_code == 413
    assert mock_file.read_calls == [
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
    ]
    assert len(mock_file._chunks) == 2

    # Exactly max_bytes succeeds cleanly
    exact_file = _ChunkedMockUploadFile([chunk, chunk])
    content = await read_bounded_upload(
        exact_file,  # type: ignore[arg-type]
        max_bytes=2 * UPLOAD_CHUNK_SIZE,
        chunk_size=UPLOAD_CHUNK_SIZE,
    )
    assert len(content) == 2 * UPLOAD_CHUNK_SIZE


@pytest.mark.asyncio
async def test_library_upload_endpoints_abort_early_with_413(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    small_limit = 2 * UPLOAD_CHUNK_SIZE
    monkeypatch.setattr(library_endpoint, "MAX_FILE_SIZE", small_limit)

    workspace = SimpleNamespace(id=1)
    member = SimpleNamespace(role=WorkspaceRole.MEMBER)
    user = SimpleNamespace(id=1)
    db = AsyncMock()
    chunk = b"a" * UPLOAD_CHUNK_SIZE

    # POST /library/datasets
    ds_file = _ChunkedMockUploadFile(
        [chunk, chunk, chunk, chunk], filename="oversized.csv"
    )
    with pytest.raises(HTTPException) as ds_exc:
        await library_endpoint.upload_dataset(
            workspace_and_member=(workspace, member),  # type: ignore[arg-type]
            file=ds_file,  # type: ignore[arg-type]
            name="oversized",
            description=None,
            file_type=FileType.CSV,
            category=DatasetCategory.DEMAND,
            tags="[]",
            db=db,
            current_user=user,  # type: ignore[arg-type]
        )
    assert ds_exc.value.status_code == 413
    assert ds_file.read_calls == [
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
    ]
    assert len(ds_file._chunks) == 1

    # POST /library/references
    ref_file = _ChunkedMockUploadFile(
        [chunk, chunk, chunk, chunk], filename="oversized.pdf"
    )
    with pytest.raises(HTTPException) as ref_exc:
        await library_endpoint.create_reference(
            workspace_and_member=(workspace, member),  # type: ignore[arg-type]
            title="Oversized paper",
            ref_type=ReferenceType.PAPER,
            description=None,
            url=None,
            authors=None,
            year=None,
            doi=None,
            tags="[]",
            file=ref_file,  # type: ignore[arg-type]
            db=db,
            current_user=user,  # type: ignore[arg-type]
        )
    assert ref_exc.value.status_code == 413
    assert ref_file.read_calls == [
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
        UPLOAD_CHUNK_SIZE,
    ]
    assert len(ref_file._chunks) == 1


@pytest.mark.asyncio
async def test_library_upload_http_413_end_to_end(
    auth_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HTTP 413 over the full FastAPI stack on both upload routes."""
    monkeypatch.setattr(library_endpoint, "MAX_FILE_SIZE", 1024)

    ws_resp = await auth_client.get("/api/v1/workspaces")
    assert ws_resp.status_code == 200
    workspace_id = ws_resp.json()[0]["id"]
    ws_headers = {"X-Workspace-Id": str(workspace_id)}
    oversized_bytes = b"0" * 2048

    ds_resp = await auth_client.post(
        "/api/v1/library/datasets",
        headers=ws_headers,
        data={
            "name": "too-big-dataset",
            "file_type": FileType.CSV.value,
            "category": DatasetCategory.DEMAND.value,
        },
        files={"file": ("big.csv", oversized_bytes, "text/csv")},
    )
    assert ds_resp.status_code == 413

    ref_resp = await auth_client.post(
        "/api/v1/library/references",
        headers=ws_headers,
        data={
            "title": "Too Big Reference",
            "ref_type": ReferenceType.PAPER.value,
        },
        files={"file": ("big.pdf", oversized_bytes, "application/pdf")},
    )
    assert ref_resp.status_code == 413


# ---------------------------------------------------------------------------
# 4. Bounded pagination on GET /api/v1/assets (non-core route)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_assets_global_enforces_pagination_bounds(
    auth_client: AsyncClient,
    environment_id: int,
) -> None:
    ok_resp = await auth_client.get(
        "/api/v1/assets",
        params={"environment_id": environment_id},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json() == []

    for bad_params in (
        {"environment_id": environment_id, "skip": -1},
        {"environment_id": environment_id, "skip": 10_001},
        {"environment_id": environment_id, "limit": 0},
        {"environment_id": environment_id, "limit": 501},
    ):
        resp = await auth_client.get("/api/v1/assets", params=bad_params)
        assert resp.status_code == 422, (
            f"Expected 422 for {bad_params}, got {resp.text}"
        )
