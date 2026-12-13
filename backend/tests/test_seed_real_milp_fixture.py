"""Tests for the real-data MILP fixture seed command.

Coverage:
  - read_profile_csv: correct parse, wrong row count, missing column
  - seed(): full integration (creates all records), idempotency, graceful
    skip on missing CSVs
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import app.seed_real_milp_fixture as seed_mod
from app.models.algorithm_comparison import AlgorithmComparison
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.environment import Environment
from app.seed_real_milp_fixture import EXPECTED_ROWS, read_profile_csv

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_profile_csv(
    path: Path,
    column_name: str,
    *,
    hours: int = EXPECTED_ROWS,
    base_value: float = 10.0,
    start: datetime = datetime(2021, 1, 1),
) -> None:
    """Write a minimal hourly profile CSV to *path*."""
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["timestamp", column_name])
        for i in range(hours):
            ts = start + timedelta(hours=i)
            writer.writerow(
                [ts.strftime("%Y-%m-%d %H:%M:%S"), round(base_value + i % 5, 2)]
            )


def _write_fixture_pair(tmp_path: Path) -> tuple[Path, Path]:
    demand = tmp_path / "demand_kw.csv"
    pv = tmp_path / "pv_kw.csv"
    _write_profile_csv(demand, "demand_kw", base_value=12.0)
    _write_profile_csv(pv, "pv_kw", base_value=8.0)
    return demand, pv


# ---------------------------------------------------------------------------
# Unit tests — pure CSV reader (no DB)
# ---------------------------------------------------------------------------


def test_read_profile_csv_parses_8760_rows(tmp_path: Path) -> None:
    csv_file = tmp_path / "demand_kw.csv"
    _write_profile_csv(csv_file, "demand_kw", base_value=15.0)

    year, values = read_profile_csv(csv_file, "demand_kw")

    assert year == 2021
    assert len(values) == EXPECTED_ROWS
    assert all(isinstance(v, float) for v in values)
    assert values[0] == pytest.approx(15.0)


def test_read_profile_csv_rejects_wrong_row_count(tmp_path: Path) -> None:
    csv_file = tmp_path / "demand_kw.csv"
    _write_profile_csv(csv_file, "demand_kw", hours=100)

    with pytest.raises(ValueError, match="expected 8760 rows"):
        read_profile_csv(csv_file, "demand_kw")


def test_read_profile_csv_rejects_missing_column(tmp_path: Path) -> None:
    csv_file = tmp_path / "bad.csv"
    _write_profile_csv(csv_file, "wrong_column", hours=EXPECTED_ROWS)

    with pytest.raises(ValueError, match="demand_kw"):
        read_profile_csv(csv_file, "demand_kw")


def test_read_profile_csv_infers_year_from_timestamp(tmp_path: Path) -> None:
    csv_file = tmp_path / "pv_kw.csv"
    _write_profile_csv(csv_file, "pv_kw", start=datetime(2019, 1, 1))

    year, values = read_profile_csv(csv_file, "pv_kw")

    assert year == 2019
    assert len(values) == EXPECTED_ROWS


# ---------------------------------------------------------------------------
# Integration tests — seed() against the test database
# ---------------------------------------------------------------------------


@pytest.mark.db
@pytest.mark.asyncio
async def test_seed_creates_all_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """seed() must create 1 environment, 1 building, 2 timeseries, 1 comparison."""
    from tests.conftest import TestSession

    demand_csv, pv_csv = _write_fixture_pair(tmp_path)
    monkeypatch.setattr(seed_mod, "DEMAND_CSV", demand_csv)
    monkeypatch.setattr(seed_mod, "PV_CSV", pv_csv)
    monkeypatch.setattr(seed_mod, "AsyncSessionLocal", TestSession)

    await seed_mod.seed()

    async with TestSession() as db:
        envs = (
            (
                await db.execute(
                    select(Environment).where(
                        Environment.name == seed_mod._ENVIRONMENT_NAME
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(envs) == 1, "expected exactly 1 environment"

        buildings = (
            (
                await db.execute(
                    select(Building).where(Building.environment_id == envs[0].id)
                )
            )
            .scalars()
            .all()
        )
        assert len(buildings) == 1, "expected exactly 1 building"

        ts_rows = (
            (
                await db.execute(
                    select(BuildingTimeSeries).where(
                        BuildingTimeSeries.building_id == buildings[0].id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(ts_rows) == 2, "expected demand + PV timeseries"
        for ts in ts_rows:
            assert ts.row_count == EXPECTED_ROWS
            assert len(ts.values) == EXPECTED_ROWS

        comps = (
            (
                await db.execute(
                    select(AlgorithmComparison).where(
                        AlgorithmComparison.building_id == buildings[0].id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(comps) == 1, "expected exactly 1 comparison"
        assert comps[0].status.value == "PENDING"
        assert comps[0].bat_capacity_kwh == pytest.approx(200.0)
        assert comps[0].pv_factor == pytest.approx(3.0)


@pytest.mark.db
@pytest.mark.asyncio
async def test_seed_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running seed() twice must produce no duplicate records."""
    from tests.conftest import TestSession

    demand_csv, pv_csv = _write_fixture_pair(tmp_path)
    monkeypatch.setattr(seed_mod, "DEMAND_CSV", demand_csv)
    monkeypatch.setattr(seed_mod, "PV_CSV", pv_csv)
    monkeypatch.setattr(seed_mod, "AsyncSessionLocal", TestSession)

    await seed_mod.seed()
    await seed_mod.seed()  # second run — must not duplicate

    async with TestSession() as db:
        env_id = (
            await db.execute(
                select(Environment.id).where(
                    Environment.name == seed_mod._ENVIRONMENT_NAME
                )
            )
        ).scalar_one()

        building_id = (
            await db.execute(
                select(Building.id).where(Building.environment_id == env_id)
            )
        ).scalar_one()

        ts_count = (
            (
                await db.execute(
                    select(BuildingTimeSeries).where(
                        BuildingTimeSeries.building_id == building_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(ts_count) == 2

        comp_count = (
            (
                await db.execute(
                    select(AlgorithmComparison).where(
                        AlgorithmComparison.building_id == building_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(comp_count) == 1


@pytest.mark.db
@pytest.mark.asyncio
async def test_seed_exits_gracefully_when_csv_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """seed() returns without error, creates no DB records when CSVs absent."""
    from tests.conftest import TestSession

    monkeypatch.setattr(seed_mod, "DEMAND_CSV", tmp_path / "demand_kw.csv")
    monkeypatch.setattr(seed_mod, "PV_CSV", tmp_path / "pv_kw.csv")
    monkeypatch.setattr(seed_mod, "AsyncSessionLocal", TestSession)

    await seed_mod.seed()  # must not raise

    async with TestSession() as db:
        envs = (
            (
                await db.execute(
                    select(Environment).where(
                        Environment.name == seed_mod._ENVIRONMENT_NAME
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(envs) == 0, "no records should be created when CSVs are missing"
