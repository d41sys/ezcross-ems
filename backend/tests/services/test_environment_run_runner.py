"""Integration tests for the environment run orchestration service.

Uses the real database but mocks CSV loading so the test stays fast and
hermetically isolated from the filesystem.
"""

from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest

from app.core.security import hash_password
from app.models.enums import SimulationStatus
from app.models.user import User
from app.repositories import environment as environment_repo
from app.repositories import environment_run as run_repo
from app.services.environment_run_runner import run_environment_run
from tests.conftest import TestSession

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
    "asset_files": {
        "electricity_demand_csv": {
            "name": "demand.csv",
            "path": "/fake/demand.csv",
            "kind": "demand",
        },
        "pv_generation_csv": {
            "name": "pv.csv",
            "path": "/fake/pv.csv",
            "kind": "production",
        },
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


def _mock_csv_loader(path: str) -> np.ndarray:
    """Return flat profile regardless of path."""
    if "demand" in path:
        return _DEMAND.copy()
    return _PV.copy()


def _mock_ai_csv_loader(path: str) -> np.ndarray:
    """Return a PV-rich daytime profile for AI dispatch tests."""
    if "demand" in path:
        return _DEMAND.copy()
    return _PV_DAYTIME.copy()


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

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="TROEF Building Model",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=_METADATA,
        )

        await run_environment_run(run.id, db, csv_loader=_mock_csv_loader)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        # Result summary is now TROEF format:
        # { [simId]: { kpis, series, hidden_fields } }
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

        await run_environment_run(run.id, db, csv_loader=_mock_csv_loader)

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

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="ai_dispatch",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=metadata,
        )

        await run_environment_run(run.id, db, csv_loader=_mock_ai_csv_loader)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        row_result = refreshed.result_summary["row-1"]
        assert set(row_result) == {"kpis", "series", "hidden_fields"}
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

        run = await run_repo.create_environment_run(
            db,
            environment_id=env.id,
            algorithm="AI Dispatch",
            selected_simulation_ids=["row-1"],
            input_metadata_snapshot=metadata,
        )

        await run_environment_run(run.id, db, csv_loader=_mock_ai_csv_loader)

        refreshed = await run_repo.get_environment_run(db, run.id)
        assert refreshed is not None
        assert refreshed.status == SimulationStatus.COMPLETED
        assert refreshed.result_summary is not None

        series = refreshed.result_summary["row-1"]["series"]
        assert max(series["grid_import"]) <= 2.5
        assert max(series["grid_export"]) <= 2.5
        assert max(series["battery_charge"]) <= 5.0
        assert max(series["battery_discharge"]) <= 5.0
