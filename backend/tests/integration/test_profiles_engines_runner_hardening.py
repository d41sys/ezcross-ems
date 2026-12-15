"""Hardening tests for building profile uploads, engine validation, and multi-year runner queries."""

from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
from fastapi import HTTPException, UploadFile
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints import building_profiles as building_profiles_endpoint
from app.models.building import Building
from app.models.enums import BuildingType, ProfileKind, SimulationStatus
from app.models.environment import Environment
from app.models.user import User
from app.repositories import building as building_repo
from app.repositories import building_timeseries as timeseries_repo
from app.repositories import environment as environment_repo
from app.repositories import environment_run as run_repo
from app.services import building_endpoint_service, building_profile_service
from app.services.environment_run_runner import (
    _validate_profile_pair,
    run_environment_run,
)
from tests.conftest import TestSession, test_engine


def _make_hourly_csv(
    column_name: str,
    *,
    year: int = 2024,
    hours: int = 8760,
    base_value: float = 10.0,
) -> bytes:
    start = datetime(year, 1, 1)
    lines = [f"timestamp,{column_name}"]
    for idx in range(hours):
        ts = start + timedelta(hours=idx)
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{base_value + (idx % 12) * 0.25:.2f}")
    return "\n".join(lines).encode("utf-8")


async def _register_user(
    client: AsyncClient, *, email: str, name: str = "Test User"
) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": name},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _setup_owned_building(
    client: AsyncClient, *, email: str = "profiles-owner@example.com"
) -> tuple[dict[str, str], int]:
    headers = await _register_user(client, email=email, name="Profiles Owner")
    env = await client.post(
        "/api/v1/environments",
        json={
            "name": "Profiles Hardening Env",
            "environment_type": "BUILDING",
            "country": "NL",
            "latitude": 52.37,
            "longitude": 4.89,
        },
        headers=headers,
    )
    assert env.status_code == 201, env.text

    building = await client.post(
        f"/api/v1/environments/{env.json()['id']}/buildings",
        json={
            "name": "Hardened Building",
            "building_type": "OFFICE",
            "floor_area_m2": 1000,
            "num_floors": 2,
            "electricity_demand_kwh_m2_yr": 85,
        },
        headers=headers,
    )
    assert building.status_code == 201, building.text
    return headers, int(building.json()["id"])


class _StreamingMockUploadFile:
    """Mock UploadFile that serves bounded chunks and tracks read/close calls."""

    def __init__(
        self,
        *,
        total_chunks: int,
        chunk_bytes: int,
        content_type: str = "text/csv",
    ) -> None:
        self.content_type = content_type
        self.filename = "huge.csv"
        self._remaining = total_chunks
        self._chunk = b"a" * chunk_bytes
        self.read_calls = 0
        self.read_sizes: list[int] = []
        self.closed = False

    async def read(self, size: int = -1) -> bytes:
        self.read_calls += 1
        self.read_sizes.append(size)
        if self._remaining <= 0:
            return b""
        self._remaining -= 1
        if size > 0 and size < len(self._chunk):
            return self._chunk[:size]
        return self._chunk

    async def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# 1. Streaming upload OOM protection (413) & early abort
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_bounded_profile_upload_aborts_early_above_20_mib() -> None:
    chunk_size = building_profile_service.UPLOAD_CHUNK_SIZE
    max_bytes = building_profile_service.MAX_PROFILE_UPLOAD_BYTES
    expected_cap_chunks = max_bytes // chunk_size
    assert expected_cap_chunks * chunk_size == max_bytes

    mock_file = _StreamingMockUploadFile(
        total_chunks=expected_cap_chunks + 50,
        chunk_bytes=chunk_size,
    )

    with pytest.raises(building_profile_service.ProfileFileTooLargeError) as exc_info:
        await building_profile_service.read_bounded_profile_upload(
            cast(UploadFile, mock_file)
        )

    assert exc_info.value.status_code == 413
    assert "20 MiB" in exc_info.value.detail
    assert mock_file.read_calls == expected_cap_chunks + 1
    assert mock_file.closed is True
    assert all(sz == chunk_size for sz in mock_file.read_sizes)


@pytest.mark.asyncio
async def test_read_bounded_profile_upload_accepts_exact_cap_and_validates_args() -> (
    None
):
    mock_file = _StreamingMockUploadFile(total_chunks=4, chunk_bytes=256)
    data = await building_profile_service.read_bounded_profile_upload(
        cast(UploadFile, mock_file),
        max_bytes=1024,
        chunk_size=256,
    )
    assert len(data) == 1024
    assert mock_file.closed is True

    with pytest.raises(ValueError, match="max_bytes"):
        await building_profile_service.read_bounded_profile_upload(
            cast(UploadFile, _StreamingMockUploadFile(total_chunks=1, chunk_bytes=8)),
            max_bytes=0,
        )
    with pytest.raises(ValueError, match="chunk_size"):
        await building_profile_service.read_bounded_profile_upload(
            cast(UploadFile, _StreamingMockUploadFile(total_chunks=1, chunk_bytes=8)),
            chunk_size=0,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint_kind", ["demand", "pv"])
async def test_upload_endpoints_abort_streaming_oversize_file_with_413(
    endpoint_kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk_size = building_profile_service.UPLOAD_CHUNK_SIZE
    expected_cap_chunks = (
        building_profile_service.MAX_PROFILE_UPLOAD_BYTES // chunk_size
    )
    mock_file = _StreamingMockUploadFile(
        total_chunks=expected_cap_chunks + 100,
        chunk_bytes=chunk_size,
        content_type="text/csv",
    )

    async def fake_owned_building(
        db: AsyncSession, *, building_id: int, user_id: int
    ) -> SimpleNamespace:
        return SimpleNamespace(id=building_id, environment_id=1)

    monkeypatch.setattr(
        building_endpoint_service, "get_owned_building", fake_owned_building
    )

    fake_db = cast(AsyncSession, object())
    fake_user = cast(User, SimpleNamespace(id=42))
    handler = (
        building_profiles_endpoint.upload_demand_profile
        if endpoint_kind == "demand"
        else building_profiles_endpoint.upload_pv_profile
    )

    with pytest.raises(HTTPException) as exc_info:
        await handler(
            building_id=7,
            file=cast(UploadFile, mock_file),
            db=fake_db,
            current_user=fake_user,
        )

    assert exc_info.value.status_code == 413
    assert mock_file.read_calls == expected_cap_chunks + 1
    assert mock_file.closed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint_kind", ["demand", "pv"])
async def test_upload_endpoints_http_413_over_configured_cap(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    endpoint_kind: str,
) -> None:
    headers, building_id = await _setup_owned_building(
        client, email=f"cap-{endpoint_kind}@example.com"
    )
    monkeypatch.setattr(building_profile_service, "MAX_PROFILE_UPLOAD_BYTES", 1024)
    monkeypatch.setattr(building_profile_service, "UPLOAD_CHUNK_SIZE", 256)

    oversized_csv = b"timestamp,demand_kw\n" + (b"2024-01-01 00:00:00,1.0\n" * 80)
    assert len(oversized_csv) > 1024

    resp = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/{endpoint_kind}",
        headers=headers,
        files={"file": ("too-large.csv", BytesIO(oversized_csv), "text/csv")},
    )
    assert resp.status_code == 413, resp.text


# ---------------------------------------------------------------------------
# 2. Corrupt CSV, non-finite/negative value, path bounds, and IDOR checks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint_kind", ["demand", "pv"])
@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("empty", b""),
        ("whitespace_only", b"   \n\t\r\n"),
        ("bom_only", b"\xef\xbb\xbf"),
        ("nul_byte", b"timestamp,demand_kw\n2024-01-01 00:00:00,1.5\x00\n"),
        ("control_char_bel", b"timestamp,demand_kw\n2024-01-01 00:00:00,1.5\x07\n"),
        ("control_char_vt", b"timestamp,demand_kw\n2024-01-01 00:00:00,1.5\x0b\n"),
        ("control_char_del", b"timestamp,demand_kw\n2024-01-01 00:00:00,1.5\x7f\n"),
        ("non_utf8", b"\xff\xfe\xfd\x80\x81"),
    ],
)
async def test_upload_rejects_corrupt_csv_payloads_with_422(
    client: AsyncClient,
    endpoint_kind: str,
    label: str,
    payload: bytes,
) -> None:
    headers, building_id = await _setup_owned_building(
        client, email=f"corrupt-{endpoint_kind}-{label}@example.com"
    )
    resp = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/{endpoint_kind}",
        headers=headers,
        files={"file": (f"{label}.csv", BytesIO(payload), "text/csv")},
    )
    assert resp.status_code == 422, f"{endpoint_kind}/{label}: {resp.text}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint_kind", "column_name"),
    [("demand", "demand_kw"), ("pv", "pv_kw")],
)
@pytest.mark.parametrize(
    ("case_name", "bad_cell"),
    [("negative", "-2.5"), ("nan", "NaN"), ("inf", "Infinity"), ("neg_inf", "-inf")],
)
async def test_upload_rejects_negative_and_non_finite_values_with_422(
    client: AsyncClient,
    endpoint_kind: str,
    column_name: str,
    case_name: str,
    bad_cell: str,
) -> None:
    headers, building_id = await _setup_owned_building(
        client, email=f"badval-{endpoint_kind}-{case_name}@example.com"
    )
    valid_csv = _make_hourly_csv(column_name, year=2024, hours=8760).decode("utf-8")
    lines = valid_csv.splitlines()
    lines[10] = f"2024-01-01 09:00:00,{bad_cell}"
    mutated = "\n".join(lines).encode("utf-8")

    resp = await client.post(
        f"/api/v1/buildings/{building_id}/profiles/{endpoint_kind}",
        headers=headers,
        files={"file": (f"{case_name}.csv", BytesIO(mutated), "text/csv")},
    )
    assert resp.status_code == 422, f"{endpoint_kind}/{case_name}: {resp.text}"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), -0.01])
async def test_upload_profile_defense_in_depth_rejects_bad_parsed_values(
    monkeypatch: pytest.MonkeyPatch,
    bad_value: float,
) -> None:
    async def fake_owned_building(
        db: AsyncSession, *, building_id: int, user_id: int
    ) -> SimpleNamespace:
        return SimpleNamespace(id=building_id, environment_id=1)

    monkeypatch.setattr(
        building_endpoint_service, "get_owned_building", fake_owned_building
    )
    monkeypatch.setattr(
        building_profile_service,
        "parse_demand_csv",
        lambda content, expected_hours=8760: SimpleNamespace(
            values=[1.0] * 8759 + [bad_value]
        ),
    )

    csv_bytes = _make_hourly_csv("demand_kw", year=2024, hours=10)

    async def read_csv() -> bytes:
        return csv_bytes

    with pytest.raises(building_profile_service.InvalidProfileDataError) as exc_info:
        await building_profile_service.upload_profile(
            cast(AsyncSession, object()),
            building_id=7,
            user_id=1,
            kind=ProfileKind.DEMAND,
            content_type="text/csv",
            read_content=read_csv,
        )
    assert exc_info.value.status_code == 422


@pytest.mark.asyncio
async def test_building_profiles_path_bounds_and_foreign_building_404(
    client: AsyncClient,
) -> None:
    owner_headers, building_id = await _setup_owned_building(
        client, email="owner-bounds@example.com"
    )
    other_headers = await _register_user(
        client, email="foreign-user@example.com", name="Other User"
    )
    sample_csv = _make_hourly_csv("demand_kw", year=2024, hours=10)

    # building_id=0 and negative IDs -> 422
    for bad_id in (0, -5):
        post_demand = await client.post(
            f"/api/v1/buildings/{bad_id}/profiles/demand",
            headers=owner_headers,
            files={"file": ("d.csv", BytesIO(sample_csv), "text/csv")},
        )
        assert post_demand.status_code == 422

        post_pv = await client.post(
            f"/api/v1/buildings/{bad_id}/profiles/pv",
            headers=owner_headers,
            files={"file": ("p.csv", BytesIO(sample_csv), "text/csv")},
        )
        assert post_pv.status_code == 422

        get_list = await client.get(
            f"/api/v1/buildings/{bad_id}/profiles",
            headers=owner_headers,
        )
        assert get_list.status_code == 422

        del_prof = await client.delete(
            f"/api/v1/buildings/{bad_id}/profiles/demand/2024",
            headers=owner_headers,
        )
        assert del_prof.status_code == 422

    # Out-of-range year on delete -> 422
    for bad_year in (1899, 2201):
        del_bad_year = await client.delete(
            f"/api/v1/buildings/{building_id}/profiles/demand/{bad_year}",
            headers=owner_headers,
        )
        assert del_bad_year.status_code == 422

    # Foreign building -> 404 across all profile endpoints (no existence oracle)
    for method, url, kwargs in (
        (
            "POST",
            f"/api/v1/buildings/{building_id}/profiles/demand",
            {"files": {"file": ("d.csv", BytesIO(sample_csv), "text/csv")}},
        ),
        (
            "POST",
            f"/api/v1/buildings/{building_id}/profiles/pv",
            {"files": {"file": ("p.csv", BytesIO(sample_csv), "text/csv")}},
        ),
        ("GET", f"/api/v1/buildings/{building_id}/profiles", {}),
        ("DELETE", f"/api/v1/buildings/{building_id}/profiles/demand/2024", {}),
    ):
        resp = await client.request(method, url, headers=other_headers, **kwargs)
        assert resp.status_code == 404, f"{method} {url}: {resp.text}"


# ---------------------------------------------------------------------------
# 3. Engines path & query validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_engines_algorithms_path_and_service_validation(
    client: AsyncClient,
) -> None:
    headers = await _register_user(client, email="engines-val@example.com")

    # Invalid engine_id patterns -> 422
    for bad_engine_id in ("bad!id", "UPPERCASE", "has space", "a.b", "a" * 65):
        resp = await client.get(
            f"/api/v1/engines/{bad_engine_id}/algorithms",
            headers=headers,
        )
        assert resp.status_code == 422, f"{bad_engine_id}: {resp.text}"

    # Invalid service query values -> 422
    for bad_service in ("optimization", "forecast", "invalid", ""):
        resp = await client.get(
            "/api/v1/engines/ezcross/algorithms",
            params={"service": bad_service},
            headers=headers,
        )
        assert resp.status_code == 422, f"service={bad_service!r}: {resp.text}"

    # Valid service values -> 200
    fc_resp = await client.get(
        "/api/v1/engines/ezcross/algorithms",
        params={"service": "forecasting"},
        headers=headers,
    )
    assert fc_resp.status_code == 200, fc_resp.text
    fc_items = fc_resp.json()
    assert len(fc_items) > 0
    assert all(item["service"] == "forecasting" for item in fc_items)

    opt_resp = await client.get(
        "/api/v1/engines/ezcross/algorithms",
        params={"service": "optimisation"},
        headers=headers,
    )
    assert opt_resp.status_code == 200, opt_resp.text
    opt_items = opt_resp.json()
    assert len(opt_items) > 0
    assert all(item["service"] == "optimisation" for item in opt_items)

    # Valid pattern, unknown engine -> 404
    missing_resp = await client.get(
        "/api/v1/engines/unknown_engine_99/algorithms",
        headers=headers,
    )
    assert missing_resp.status_code == 404, missing_resp.text


# ---------------------------------------------------------------------------
# 4. Multi-year scoped building runner O(1) SQL query hardening
# ---------------------------------------------------------------------------


def _build_multi_year_metadata(
    building_id: int,
    rows: list[tuple[str, int]],
) -> dict[str, Any]:
    simulation_rows: list[dict[str, Any]] = []
    for row_id, year in rows:
        simulation_rows.append(
            {
                "id": row_id,
                "description": f"Year {year} ({row_id})",
                "year": str(year),
                "pvFactor": "1.0",
                "batteryCapacity": "1.0",
                "batteryScale": "10.0",
                "batteryCycle": "1",
                "batteryUse": "100",
                "batteryRate": "5.0",
                "socMin": "10.0",
                "socMax": "90.0",
                "socLast": "50.0",
                "powerContract": "25.0",
                "chargeEff": "95.0",
                "dischargeEff": "95.0",
                "scopeKind": "building",
                "scopeId": building_id,
            }
        )
    return {
        "scope": {"kind": "building", "id": building_id},
        "simulation_rows": simulation_rows,
    }


async def _create_env_and_building(
    db: AsyncSession, *, email: str, name: str
) -> tuple[Environment, Building]:
    user = User(email=email, password_hash="x", name=name)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    env = await environment_repo.create_environment(
        db,
        user_id=user.id,
        name=name,
        country="NL",
    )
    building = await building_repo.create_building(
        db,
        env.id,
        name=f"{name} Building",
        building_type=BuildingType.OFFICE,
        floor_area_m2=1000.0,
    )
    return env, building


def _unused_csv_loader(path: str) -> np.ndarray:
    raise AssertionError(f"Scoped building run must not invoke CSV loader ({path})")


@pytest.mark.asyncio
async def test_multi_year_scoped_run_executes_single_building_timeseries_select() -> (
    None
):
    async with TestSession() as db:
        env, building = await _create_env_and_building(
            db, email="multiyear-o1@example.com", name="Multi-Year O1"
        )
        for year, base_d, base_p in (
            (2023, 4.0, 1.5),
            (2024, 5.0, 2.0),
            (2025, 6.0, 2.5),
        ):
            await timeseries_repo.upsert_building_timeseries(
                db,
                building_id=building.id,
                kind=ProfileKind.DEMAND,
                year=year,
                values=[base_d] * 8760,
            )
            await timeseries_repo.upsert_building_timeseries(
                db,
                building_id=building.id,
                kind=ProfileKind.PV,
                year=year,
                values=[base_p] * 8760,
            )

        rows = [
            ("row-2023", 2023),
            ("row-2024-a", 2024),
            ("row-2024-b", 2024),
            ("row-2025", 2025),
        ]
        metadata = _build_multi_year_metadata(building.id, rows)
        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=[row_id for row_id, _ in rows],
            input_metadata_snapshot=metadata,
        )

        ts_selects: list[str] = []

        def _count_ts_selects(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            sql_lower = statement.lower()
            if "select" in sql_lower and "building_timeseries" in sql_lower:
                ts_selects.append(statement)

        event.listen(
            test_engine.sync_engine, "before_cursor_execute", _count_ts_selects
        )
        try:
            await run_environment_run(run.id, db, csv_loader=_unused_csv_loader)
        finally:
            event.remove(
                test_engine.sync_engine, "before_cursor_execute", _count_ts_selects
            )

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED, refreshed.error_message
        assert set(refreshed.result_summary or {}) == {row_id for row_id, _ in rows}
        assert len(ts_selects) == 1, (
            f"Expected exactly 1 bulk building_timeseries SELECT for 3-year run, "
            f"got {len(ts_selects)}"
        )


@pytest.mark.asyncio
async def test_multi_year_scoped_run_reports_exact_missing_profile_error() -> None:
    async with TestSession() as db:
        env, building = await _create_env_and_building(
            db, email="multiyear-missing@example.com", name="Multi-Year Missing"
        )
        # Store 2023 (both), 2024 (both), 2025 (demand only -> PV missing)
        for year in (2023, 2024, 2025):
            await timeseries_repo.upsert_building_timeseries(
                db,
                building_id=building.id,
                kind=ProfileKind.DEMAND,
                year=year,
                values=[5.0] * 8760,
            )
        for year in (2023, 2024):
            await timeseries_repo.upsert_building_timeseries(
                db,
                building_id=building.id,
                kind=ProfileKind.PV,
                year=year,
                values=[2.0] * 8760,
            )

        rows = [("row-2023", 2023), ("row-2024", 2024), ("row-2025", 2025)]
        metadata = _build_multi_year_metadata(building.id, rows)
        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=[row_id for row_id, _ in rows],
            input_metadata_snapshot=metadata,
        )

        ts_selects: list[str] = []

        def _count_ts_selects(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            sql_lower = statement.lower()
            if "select" in sql_lower and "building_timeseries" in sql_lower:
                ts_selects.append(statement)

        event.listen(
            test_engine.sync_engine, "before_cursor_execute", _count_ts_selects
        )
        try:
            await run_environment_run(run.id, db, csv_loader=_unused_csv_loader)
        finally:
            event.remove(
                test_engine.sync_engine, "before_cursor_execute", _count_ts_selects
            )

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.FAILED
        assert refreshed.error_message == (
            f"Building {building.id} has no PV profile for 2025;"
            " upload it before running"
        )
        assert len(ts_selects) == 1


def test_validate_profile_pair_checks_missing_length_and_finiteness() -> None:
    valid_d = SimpleNamespace(values=[2.0] * 8760)
    valid_p = SimpleNamespace(values=[1.0] * 8760)

    d_arr, p_arr = _validate_profile_pair(7, 2025, valid_d, valid_p)
    assert d_arr.shape == (8760,)
    assert p_arr.shape == (8760,)
    d_arr[0] = 999.0
    assert valid_d.values[0] == 2.0

    with pytest.raises(
        ValueError,
        match="Building 7 has no demand profile for 2025; upload it before running",
    ):
        _validate_profile_pair(7, 2025, None, valid_p)

    with pytest.raises(
        ValueError,
        match="Building 7 has no PV profile for 2025; upload it before running",
    ):
        _validate_profile_pair(7, 2025, valid_d, None)

    with pytest.raises(ValueError, match="8760 hourly values"):
        _validate_profile_pair(7, 2025, SimpleNamespace(values=[1.0] * 10), valid_p)

    with pytest.raises(ValueError, match="non-finite"):
        _validate_profile_pair(
            7,
            2025,
            valid_d,
            SimpleNamespace(values=[1.0] * 8759 + [float("nan")]),
        )
