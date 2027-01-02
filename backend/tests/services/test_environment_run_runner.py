"""Integration tests for the environment run orchestration service.

Uses the real database and stores the site's CSV files in a temporary folder.
"""

from __future__ import annotations

import asyncio
import io
from copy import deepcopy
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.building import Building
from app.models.building_timeseries import BuildingTimeSeries
from app.models.enums import BuildingType, ProfileKind, SimulationStatus
from app.models.environment import Environment
from app.models.environment_run import EnvironmentRun
from app.models.user import User
from app.repositories import building as building_repo
from app.repositories import building_timeseries as timeseries_repo
from app.repositories import environment as environment_repo
from app.repositories import environment_run as run_repo
from app.services import environment_file_storage, environment_run_runner
from app.services.environment_run_runner import run_environment_run
from tests.conftest import TestSession, wait_until_blocking

pytestmark = pytest.mark.db

# Synthetic test data — two simple simulation rows
_SIMULATION_ROW_1 = {
    "id": "row-1",
    "description": "No Battery",
    "year": "2025",
    "isThermal": "0",
    "retrofitPackage": "basecase",
    "retrofitParameters": "",
    "pvFactor": "1.00",
    "batteryCapacity": "0.00",
    "batteryScale": "1.00",
    "batteryCycle": "1",
    "batteryUse": "100",
    "batteryRate": "0.00",
    "socMin": "0.00",
    "socMax": "90.00",
    "socLast": "50.00",
    "powerContract": "50.00",
    "chargeEff": "95.00",
    "dischargeEff": "95.00",
    "status": "pending",
}

_METADATA = {
    "building_info": {
        "name": "Test Building",
        "groupBuildingId": "B001",
        "address": "Eindhoven",
        "useThermalDemand": True,
        "parameterFileName": "",
        "weatherAddress": "Eindhoven Airport",
        "retrofitPackage": "Basecase",
        "retrofitParameters": "5.25,3.5,1.43,0.5",
    },
    "canvas_state": {
        "hasPv": True,
        "hasBess": False,
        "hasHeatPump": False,
        "hasBoiler": False,
        "nodeStates": {},
        "nodePositions": {},
    },
    "simulation_rows": [_SIMULATION_ROW_1],
}

# Simple synthetic yearly profiles
_DEMAND = np.full(8760, 3.0)
_PV = np.full(8760, 1.0)
_PV_DAYTIME = np.tile(
    np.array([0.0] * 6 + [2.0] * 4 + [6.0] * 8 + [0.0] * 6),
    365,
)


async def _create_test_user() -> int:
    """Insert a test user (or return existing id if already present)."""
    from sqlalchemy import select as sa_select

    async with TestSession() as db:
        existing = await db.execute(
            sa_select(User).where(User.email == "runner-test@example.com")
        )
        user = existing.scalar_one_or_none()
        if user is not None:
            return int(user.id)
        user = User(
            email="runner-test@example.com",
            name="Runner Test",
            password_hash=hash_password("test1234"),
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return int(user.id)


@pytest.fixture(autouse=True)
def _private_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(environment_file_storage, "_STORAGE_ROOT", tmp_path)
    monkeypatch.setattr(environment_file_storage, "_OLD_STORAGE_ROOT", tmp_path)


async def _upload_site_files(
    db: AsyncSession, env: Environment, pv: np.ndarray
) -> None:
    """Store the site's demand and *pv* the way the upload endpoints do."""
    for category, values in (("demand", _DEMAND), ("production", pv)):
        content = "\n".join(["value", *(str(value) for value in values)]).encode()
        await environment_file_storage.store_environment_input_file(
            environment_id=env.id,
            category=category,
            upload=UploadFile(io.BytesIO(content), filename=f"{category}.csv"),
            db=db,
        )


@pytest.mark.asyncio
async def test_run_completes_and_persists_kpis() -> None:
    """Full happy-path: run is created → orchestrated → COMPLETED with KPIs."""
    user_id = await _create_test_user()
    async with TestSession() as db:
        env = await environment_repo.create_environment(
            db,
            user_id=user_id,
            name="Runner Test Env",
            country="NL",
            metadata=_METADATA,
        )
        await _upload_site_files(db, env, _PV)

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=_METADATA,
        )

        await run_environment_run(run.id, db)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        # Result summary is now TROEF format:
        # { [simId]: { kpis, series, hidden_fields, inputs } }
        assert "row-1" in refreshed.result_summary
        row_result = refreshed.result_summary["row-1"]
        assert "kpis" in row_result, "Missing kpis block"
        assert "series" in row_result, "Missing series block"
        for kpi_key in ("sc", "ss", "bess", "fp", "cap", "cost"):
            assert kpi_key in row_result["kpis"], f"Missing KPI: {kpi_key}"
        for series_key in (
            "demand",
            "pv",
            "grid_import",
            "grid_export",
            "battery_charge",
            "battery_discharge",
            "soc",
            "net_load",
        ):
            assert series_key in row_result["series"], f"Missing series: {series_key}"
            assert len(row_result["series"][series_key]) == 8760, (
                f"Expected 8760 pts for {series_key}"
            )


@pytest.mark.asyncio
async def test_run_marked_failed_on_bad_metadata() -> None:
    """Runner marks the run FAILED gracefully when no simulation rows are selected."""
    user_id = await _create_test_user()
    async with TestSession() as db:
        env = await environment_repo.create_environment(
            db,
            user_id=user_id,
            name="Bad Metadata Env",
            country="NL",
            metadata={},
        )

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=[],
            input_metadata_snapshot={},
        )

        await run_environment_run(run.id, db)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.FAILED
        assert refreshed.error_message is not None


@pytest.mark.asyncio
async def test_ai_dispatch_run_completes_with_troef_payload_shape() -> None:
    user_id = await _create_test_user()
    metadata = deepcopy(_METADATA)
    metadata["simulation_rows"][0] = {
        **metadata["simulation_rows"][0],
        "description": "AI Battery",
        "batteryCapacity": "1.00",
        "batteryScale": "12.00",
        "batteryRate": "4.00",
        "powerContract": "4.00",
        "socMin": "10.00",
        "socMax": "90.00",
        "socLast": "50.00",
    }

    async with TestSession() as db:
        env = await environment_repo.create_environment(
            db,
            user_id=user_id,
            name="AI Dispatch Env",
            country="NL",
            metadata=metadata,
        )
        await _upload_site_files(db, env, _PV_DAYTIME)

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="ai_dispatch",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=metadata,
        )

        await run_environment_run(run.id, db)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        row_result = refreshed.result_summary["row-1"]
        assert set(row_result) == {"kpis", "series", "hidden_fields", "inputs"}
        for kpi_key in ("sc", "ss", "bess", "fp", "cap", "cost"):
            assert kpi_key in row_result["kpis"]
        for series_key in (
            "demand",
            "pv",
            "grid_import",
            "grid_export",
            "battery_charge",
            "battery_discharge",
            "soc",
            "net_load",
        ):
            assert len(row_result["series"][series_key]) == 8760


@pytest.mark.asyncio
async def test_ai_dispatch_respects_environment_power_contract() -> None:
    user_id = await _create_test_user()
    metadata = deepcopy(_METADATA)
    metadata["simulation_rows"][0] = {
        **metadata["simulation_rows"][0],
        "batteryCapacity": "1.00",
        "batteryScale": "12.00",
        "batteryRate": "5.00",
        "powerContract": "2.50",
        "socMin": "10.00",
        "socMax": "90.00",
        "socLast": "50.00",
    }

    async with TestSession() as db:
        env = await environment_repo.create_environment(
            db,
            user_id=user_id,
            name="AI Dispatch Limit Env",
            country="NL",
            metadata=metadata,
        )
        await _upload_site_files(db, env, _PV_DAYTIME)

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="AI Dispatch",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=metadata,
        )

        await run_environment_run(run.id, db)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        series = refreshed.result_summary["row-1"]["series"]
        assert max(series["grid_import"]) <= 2.5
        assert max(series["grid_export"]) <= 2.5
        assert max(series["battery_charge"]) <= 5.0
        assert max(series["battery_discharge"]) <= 5.0


# ── Explicit building scope: the run consumes that building's stored profiles ──


async def _scoped_env_with_buildings(
    db: AsyncSession, *, name: str
) -> tuple[Environment, Building, Building]:
    user_id = await _create_test_user()
    env = await environment_repo.create_environment(
        db, user_id=user_id, name=name, country="NL", metadata=_METADATA
    )
    buildings = [
        await building_repo.create_building(
            db,
            env.id,
            name=label,
            building_type=BuildingType.OFFICE,
            floor_area_m2=100.0,
        )
        for label in ("Scoped A", "Scoped B")
    ]
    return env, buildings[0], buildings[1]


async def _store_profiles(
    db: AsyncSession, building: Building, *, demand: float, pv: float
) -> None:
    for kind, level in ((ProfileKind.DEMAND, demand), (ProfileKind.PV, pv)):
        await timeseries_repo.upsert_building_timeseries(
            db,
            building_id=building.id,
            kind=kind,
            year=2025,
            values=[level] * 8760,
        )


def _scoped_metadata(building: Building, **row_overrides: object) -> dict:
    metadata = deepcopy(_METADATA)
    metadata["scope"] = {
        "kind": "building",
        "id": building.id,
        "name": building.name,
        "buildingIds": [building.id],
    }
    metadata["simulation_rows"][0] = {
        **metadata["simulation_rows"][0],
        "scopeKind": "building",
        "scopeId": building.id,
        **row_overrides,
    }
    return metadata


async def _run_scoped(
    db: AsyncSession,
    env: Environment,
    metadata: dict,
    *,
    algorithm: str = "TROEF Building Model",
) -> EnvironmentRun:
    run = await run_repo.create_environment_run(
        db,
        environment_id=env.id,
        algorithm=algorithm,
        selected_simulation_ids=["row-1"],
        input_metadata_snapshot=metadata,
    )
    # The site's own files hold 3.0/1.0: any leak into the scoped run is visible.
    await _upload_site_files(db, env, _PV)
    await run_environment_run(run.id, db)
    refreshed = await run_repo.get_environment_run(db, run.id)
    assert refreshed is not None
    return refreshed


@pytest.mark.asyncio
@pytest.mark.parametrize("algorithm", ["TROEF Building Model", "ai_dispatch"])
async def test_scoped_run_uses_only_the_scoped_buildings_stored_profiles(
    algorithm: str,
) -> None:
    async with TestSession() as db:
        env, building_a, building_b = await _scoped_env_with_buildings(
            db, name=f"Scoped isolation {algorithm}"
        )
        await _store_profiles(db, building_a, demand=5.0, pv=2.0)
        await _store_profiles(db, building_b, demand=9.0, pv=0.5)

        run_a = await _run_scoped(
            db, env, _scoped_metadata(building_a), algorithm=algorithm
        )
        run_b = await _run_scoped(
            db, env, _scoped_metadata(building_b), algorithm=algorithm
        )

        for run, demand, pv in ((run_a, 5.0, 2.0), (run_b, 9.0, 0.5)):
            assert run.status == SimulationStatus.COMPLETED, run.error_message
            series = run.result_summary["row-1"]["series"]
            assert set(series["demand"]) == {demand}
            assert set(series["pv"]) == {pv}


@pytest.mark.asyncio
async def test_scoped_run_rejects_building_of_another_environment() -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(db, name="Scoped env 1")
        other_env, other_building, _ = await _scoped_env_with_buildings(
            db, name="Scoped env 2"
        )
        await _store_profiles(db, other_building, demand=7.0, pv=1.0)

        run = await _run_scoped(db, env, _scoped_metadata(other_building))

        assert run.status == SimulationStatus.FAILED
        assert "does not belong" in (run.error_message or "")
        assert run.result_summary is None
        assert other_env.id != env.id and building_a.environment_id == env.id


@pytest.mark.asyncio
async def test_scoped_run_fails_without_profiles_instead_of_using_defaults() -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(db, name="Scoped missing")
        await timeseries_repo.upsert_building_timeseries(
            db,
            building_id=building_a.id,
            kind=ProfileKind.DEMAND,
            year=2025,
            values=[5.0] * 8760,
        )

        run = await _run_scoped(db, env, _scoped_metadata(building_a))

        assert run.status == SimulationStatus.FAILED
        assert "no PV profile for 2025" in (run.error_message or "")


@pytest.mark.asyncio
async def test_scoped_run_rejects_row_stamped_for_another_building() -> None:
    async with TestSession() as db:
        env, building_a, building_b = await _scoped_env_with_buildings(
            db, name="Scoped foreign row"
        )
        await _store_profiles(db, building_a, demand=5.0, pv=2.0)

        run = await _run_scoped(
            db, env, _scoped_metadata(building_a, scopeId=building_b.id)
        )

        assert run.status == SimulationStatus.FAILED
        assert f"not building {building_a.id}" in (run.error_message or "")


@pytest.mark.asyncio
async def test_community_scope_is_not_run_by_the_single_building_solver() -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(
            db, name="Scoped community"
        )
        metadata = _scoped_metadata(building_a)
        metadata["scope"] = {**metadata["scope"], "kind": "community"}

        run = await _run_scoped(db, env, metadata)

        assert run.status == SimulationStatus.FAILED
        assert "TROEF LEC Model" in (run.error_message or "")


@pytest.mark.asyncio
async def test_lec_algorithm_rejects_building_scope() -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(
            db, name="Scoped LEC/building"
        )
        metadata = _scoped_metadata(building_a)
        metadata["lec_id"] = building_a.id

        run = await _run_scoped(db, env, metadata, algorithm="TROEF LEC Model")

        assert run.status == SimulationStatus.FAILED
        assert "runs a community" in (run.error_message or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("lec_id", "row_scope_id", "expected"),
    [
        (11, 11, "does not match lec_id"),  # scope id 12 != lec_id 11
        (12, 99, "not community 12"),  # row stamped for another community
    ],
)
async def test_lec_run_scope_must_match_lec_id_and_rows(
    lec_id: int, row_scope_id: int, expected: str
) -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(
            db, name="Scoped LEC mismatch"
        )
        metadata = _scoped_metadata(building_a)
        metadata["scope"] = {**metadata["scope"], "kind": "community", "id": 12}
        metadata["lec_id"] = lec_id
        metadata["simulation_rows"][0] = {
            **metadata["simulation_rows"][0],
            "scopeKind": "community",
            "scopeId": row_scope_id,
        }

        run = await _run_scoped(db, env, metadata, algorithm="TROEF LEC Model")

        assert run.status == SimulationStatus.FAILED
        assert expected in (run.error_message or "")


@pytest.mark.asyncio
async def test_scoped_run_loads_each_year_profile_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with TestSession() as db:
        env, building_a, _ = await _scoped_env_with_buildings(db, name="Scoped cache")
        await _store_profiles(db, building_a, demand=5.0, pv=2.0)
        metadata = _scoped_metadata(building_a)
        metadata["simulation_rows"].append(
            {**metadata["simulation_rows"][0], "id": "row-2", "description": "second"}
        )
        calls: list[tuple[int, str]] = []
        original = timeseries_repo.get_building_timeseries

        async def counting(*args: object, **kwargs: object) -> object:
            calls.append((kwargs["year"], kwargs["kind"]))  # type: ignore[arg-type]
            return await original(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(timeseries_repo, "get_building_timeseries", counting)
        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=["row-1", "row-2"],
            input_metadata_snapshot=metadata,
        )
        await run_environment_run(run.id, db)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED, refreshed.error_message
        assert set(refreshed.result_summary) == {"row-1", "row-2"}
        assert len(calls) == 2  # demand + PV for 2025, shared by both rows


@pytest.mark.asyncio
async def test_profiles_that_change_while_a_run_reads_them_are_not_mixed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with TestSession() as db:
        env, building, _ = await _scoped_env_with_buildings(db, name="Edited halfway")
        await _store_profiles(db, building, demand=5.0, pv=2.0)
        read = timeseries_repo.get_building_timeseries

        async def edited_after_the_first(*args: Any, **kwargs: Any) -> Any:
            series = await read(*args, **kwargs)
            if args[0] is db and kwargs["kind"] is ProfileKind.DEMAND:
                async with TestSession() as other:
                    await _store_profiles(other, building, demand=50.0, pv=20.0)
            return series

        monkeypatch.setattr(
            timeseries_repo, "get_building_timeseries", edited_after_the_first
        )
        run = await _run_scoped(db, env, _scoped_metadata(building))

        assert run.status == SimulationStatus.COMPLETED, run.error_message
        series = run.result_summary["row-1"]["series"]
        assert (set(series["demand"]), set(series["pv"])) == ({5.0}, {2.0})


@pytest.mark.asyncio
async def test_a_run_that_waited_for_an_edit_uses_it() -> None:
    async with TestSession() as db, TestSession() as other:
        env, building, _ = await _scoped_env_with_buildings(db, name="Waits")
        metadata = _scoped_metadata(building)
        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=metadata,
        )
        (await other.get_one(Environment, env.id)).description = "Two streets"
        for kind, level in ((ProfileKind.DEMAND, 5.0), (ProfileKind.PV, 2.0)):
            other.add(
                BuildingTimeSeries(
                    building_id=building.id,
                    kind=kind,
                    year=2025,
                    values=[level] * 8760,
                    row_count=8760,
                )
            )
        await other.flush()
        running = asyncio.create_task(run_environment_run(run.id, db))
        await wait_until_blocking(other)
        await other.commit()
        await running

        assert run.status == SimulationStatus.COMPLETED, run.error_message
        assert set(run.result_summary["row-1"]["series"]["demand"]) == {5.0}


@pytest.mark.asyncio
async def test_an_environment_can_be_saved_while_its_run_is_solved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with TestSession() as db:
        env, building, _ = await _scoped_env_with_buildings(db, name="Saved meanwhile")
        await _store_profiles(db, building, demand=5.0, pv=2.0)
        solve = environment_run_runner._solve_single_row
        locked: list[bool] = []

        def watched(*args: Any) -> dict[str, Any]:
            locked.append(db.in_transaction())
            return solve(*args)

        monkeypatch.setattr(environment_run_runner, "_solve_single_row", watched)
        run = await _run_scoped(db, env, _scoped_metadata(building))

        assert run.status == SimulationStatus.COMPLETED, run.error_message
        assert locked == [False]
