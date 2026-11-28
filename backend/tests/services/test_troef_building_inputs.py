"""Tests for environment metadata → TROEF runtime input mapping."""

import pytest

from app.services.troef.building_inputs import (
    TroefBuildingRuntimeInput,
    map_metadata_to_runtime,
)

FULL_METADATA = {
    "building_info": {
        "name": "Test Building",
        "groupBuildingId": "GRP-001",
        "address": "1 Test St",
        "useThermalDemand": False,
        "parameterFileName": "params.csv",
        "parameterFilePath": "/uploads/environments/1/1_building_parameters.csv",
        "weatherAddress": "Amsterdam",
        "retrofitPackage": "none",
        "retrofitParameters": "{}",
    },
    "asset_files": {
        "electricity_demand_csv": {
            "fileName": "demand.csv",
            "filePath": "/uploads/environments/1/1_demand.csv",
        },
        "pv_generation_csv": {
            "fileName": "pv.csv",
            "filePath": "/uploads/environments/1/1_production.csv",
        },
    },
    "simulation_rows": [
        {
            "id": "row-1",
            "label": "Scenario A",
            "pvFactor": 1.0,
            "batFactor": 1.0,
            "batCycle": 300,
            "socMax": 0.9,
            "socMin": 0.1,
            "socLast": 0.5,
            "simPowerUse": 5.0,
            "simPowerContract": 10.0,
            "batCap": 10.0,
            "batLimRate": 5.0,
            "batChEff": 0.95,
            "batDischEff": 0.95,
            "simYear": 2024,
            "batSocInit": 0.3,
            "batRamp": 1.0,
        }
    ],
}


def test_map_metadata_to_runtime_basic():
    """Maps full metadata + sim row to TroefBuildingRuntimeInput."""
    result = map_metadata_to_runtime(
        metadata=FULL_METADATA,
        simulation_row_id="row-1",
        environment_id=1,
    )
    assert isinstance(result, TroefBuildingRuntimeInput)
    assert result.environment_id == 1
    assert result.simulation_row_id == "row-1"
    assert result.bat_cap == 10.0
    assert result.soc_max == 0.9
    assert result.bat_cycle == 300
    assert result.sim_power_contract == 10.0
    assert result.demand_csv_path == "/uploads/environments/1/1_demand.csv"
    assert result.pv_csv_path == "/uploads/environments/1/1_production.csv"


def test_map_metadata_uses_uploaded_paths():
    """Uploaded file paths are preferred over defaults."""
    result = map_metadata_to_runtime(
        metadata=FULL_METADATA,
        simulation_row_id="row-1",
        environment_id=1,
    )
    assert "1_demand.csv" in result.demand_csv_path
    assert "1_production.csv" in result.pv_csv_path


def test_map_metadata_preserves_hidden_fields():
    """Hidden/dormant fields (batSocInit, batRamp) are in hidden_fields."""
    result = map_metadata_to_runtime(
        metadata=FULL_METADATA,
        simulation_row_id="row-1",
        environment_id=1,
    )
    assert result.hidden_fields.get("bat_soc_init") == 0.3
    assert result.hidden_fields.get("bat_ramp") == 1.0


def test_map_metadata_missing_row_raises():
    """Raises ValueError if simulation_row_id not found."""
    with pytest.raises(ValueError, match="row-999"):
        map_metadata_to_runtime(
            metadata=FULL_METADATA,
            simulation_row_id="row-999",
            environment_id=1,
        )


def test_map_metadata_no_upload_uses_default_path():
    """Falls back to default path when no upload exists for demand."""
    metadata_no_upload = {**FULL_METADATA, "asset_files": {}}
    result = map_metadata_to_runtime(
        metadata=metadata_no_upload,
        simulation_row_id="row-1",
        environment_id=1,
    )
    # Should fall back to something (default path, not None)
    assert result.demand_csv_path is not None
    assert len(result.demand_csv_path) > 0
