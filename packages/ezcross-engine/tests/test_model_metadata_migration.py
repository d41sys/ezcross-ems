"""Unit tests for model metadata separation (Phase 1).

Tests backward-compatible manifest migration from v1 to v2 format.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from ezcross_engine.forecasting.models import (
    ForecastModelManifest,
    ForecastModelRegistryError,
    InferenceConstraints,
    TrainingConfig,
    _read_manifest,
)


def test_v1_manifest_fields_accessible(tmp_path: Path) -> None:
    """v1 manifests should preserve backward compatibility."""
    manifest_data = {
        "model_id": "test-model-v1",
        "model_name": "Test Model v1",
        "model_version": 1,
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": 60,
        "horizon_steps": 24,
        "created_at": "2026-01-01T00:00:00Z",
        "artifact": "model.pkl",
        "artifact_sha256": "a" * 64,
        "feature_columns": ["temp", "humidity"],
        "input_chunk_length": 168,
        "output_chunk_length": 24,
    }

    model_dir = tmp_path / "test-model-v1"
    model_dir.mkdir()
    (model_dir / "model.json").write_text(json.dumps(manifest_data))

    manifest = _read_manifest(model_dir / "model.json")

    # v1 fields should still work
    assert manifest.resolution_minutes == 60
    assert manifest.horizon_steps == 24
    assert manifest.feature_columns == ["temp", "humidity"]
    assert manifest.input_chunk_length == 168
    assert manifest.output_chunk_length == 24


def test_v1_manifest_auto_migrates_to_v2(tmp_path: Path) -> None:
    """v1 manifests should auto-migrate to v2 structure."""
    manifest_data = {
        "model_id": "test-model-v1",
        "model_name": "Test Model v1",
        "model_version": 1,
        "algorithm_id": "tide",
        "target_role": "load",
        "resolution_minutes": 60,
        "horizon_steps": 24,
        "created_at": "2026-01-01T00:00:00Z",
        "artifact": "model.pkl",
        "artifact_sha256": "a" * 64,
        "feature_columns": ["temp", "humidity"],
        "input_chunk_length": 168,
        "output_chunk_length": 24,
    }

    model_dir = tmp_path / "test-model-v1"
    model_dir.mkdir()
    (model_dir / "model.json").write_text(json.dumps(manifest_data))

    manifest = _read_manifest(model_dir / "model.json")

    # Should have v2 structure
    assert manifest.training_config is not None
    assert manifest.inference_constraints is not None

    # Training config migrated correctly
    assert manifest.training_config.trained_resolution_minutes == 60
    assert manifest.training_config.output_chunk_length == 24
    assert manifest.training_config.input_chunk_length == 168
    assert manifest.training_config.trained_covariates == ["temp", "humidity"]

    # Inference constraints generated
    assert manifest.inference_constraints.min_resolution_minutes == 60
    assert manifest.inference_constraints.max_resolution_minutes == 60
    assert manifest.inference_constraints.min_horizon_steps == 1
    assert manifest.inference_constraints.max_horizon_steps is None  # Unlimited
    assert manifest.inference_constraints.required_covariates == []
    assert manifest.inference_constraints.optional_covariates == ["temp", "humidity"]


def test_v2_manifest_loads_natively(tmp_path: Path) -> None:
    """v2 manifests should load without migration."""
    manifest_data = {
        "model_id": "test-model-v2",
        "model_name": "Test Model v2",
        "model_version": 1,
        "algorithm_id": "tide",
        "target_role": "load",
        "created_at": "2026-01-01T00:00:00Z",
        "artifact": "model.pkl",
        "artifact_sha256": "a" * 64,
        "training_config": {
            "input_chunk_length": 168,
            "output_chunk_length": 24,
            "trained_resolution_minutes": 60,
            "trained_covariates": ["temp", "humidity"],
            "time_column": "DateTime",
        },
        "inference_constraints": {
            "min_resolution_minutes": 15,
            "max_resolution_minutes": 120,
            "min_horizon_steps": 1,
            "max_horizon_steps": None,
            "required_covariates": [],
            "optional_covariates": ["temp", "humidity", "wind_speed"],
        },
    }

    model_dir = tmp_path / "test-model-v2"
    model_dir.mkdir()
    (model_dir / "model.json").write_text(json.dumps(manifest_data))

    manifest = _read_manifest(model_dir / "model.json")

    # v2 structure loaded natively
    assert manifest.training_config is not None
    assert manifest.training_config.trained_resolution_minutes == 60
    assert manifest.training_config.output_chunk_length == 24

    assert manifest.inference_constraints is not None
    assert manifest.inference_constraints.min_resolution_minutes == 15
    assert manifest.inference_constraints.max_resolution_minutes == 120
    assert manifest.inference_constraints.max_horizon_steps is None


def test_training_config_immutable() -> None:
    """TrainingConfig should be frozen."""
    config = TrainingConfig(
        input_chunk_length=168,
        output_chunk_length=24,
        trained_resolution_minutes=60,
        trained_covariates=["temp"],
    )

    with pytest.raises(Exception):  # Pydantic raises ValidationError on mutation
        config.trained_resolution_minutes = 30  # type: ignore[misc]


def test_inference_constraints_immutable() -> None:
    """InferenceConstraints should be frozen."""
    constraints = InferenceConstraints(
        min_resolution_minutes=15,
        max_resolution_minutes=120,
        required_covariates=[],
        optional_covariates=["temp"],
    )

    with pytest.raises(Exception):
        constraints.max_horizon_steps = 100  # type: ignore[misc]


def test_manifest_immutable() -> None:
    """ForecastModelManifest should be frozen."""
    manifest_data = {
        "model_id": "test",
        "model_name": "Test",
        "model_version": 1,
        "algorithm_id": "tide",
        "target_role": "load",
        "created_at": datetime.now(),
        "artifact": "model.pkl",
        "artifact_sha256": "a" * 64,
        "training_config": TrainingConfig(
            input_chunk_length=168,
            output_chunk_length=24,
            trained_resolution_minutes=60,
            trained_covariates=[],
        ),
    }

    manifest = ForecastModelManifest(**manifest_data)

    with pytest.raises(Exception):
        manifest.model_id = "changed"  # type: ignore[misc]


def test_invalid_manifest_raises_error(tmp_path: Path) -> None:
    """Invalid manifests should raise ForecastModelRegistryError."""
    invalid_data = {
        "model_id": "test",
        # Missing required fields
    }

    model_dir = tmp_path / "invalid"
    model_dir.mkdir()
    (model_dir / "model.json").write_text(json.dumps(invalid_data))

    with pytest.raises(ForecastModelRegistryError):
        _read_manifest(model_dir / "model.json")


def test_missing_manifest_raises_error(tmp_path: Path) -> None:
    """Missing manifest files should raise ForecastModelRegistryError."""
    with pytest.raises(ForecastModelRegistryError, match="Missing model manifest"):
        _read_manifest(tmp_path / "nonexistent" / "model.json")


def test_v1_to_v2_migration_preserves_all_fields(tmp_path: Path) -> None:
    """Migration should not lose any v1 fields."""
    manifest_data = {
        "model_id": "comprehensive-v1",
        "model_name": "Comprehensive Test",
        "model_version": 2,
        "algorithm_id": "lstm",
        "target_role": "generation",
        "resolution_minutes": 15,
        "horizon_steps": 96,
        "created_at": "2026-06-01T12:00:00Z",
        "artifact": "model.pkl",
        "artifact_sha256": "b" * 64,
        "feature_columns": ["f1", "f2", "f3"],
        "time_column": "timestamp",
        "input_chunk_length": 672,
        "output_chunk_length": 96,
        "compatible_engine_version": "0.2.0",
    }

    model_dir = tmp_path / "comprehensive-v1"
    model_dir.mkdir()
    (model_dir / "model.json").write_text(json.dumps(manifest_data))

    manifest = _read_manifest(model_dir / "model.json")

    # All v1 fields preserved
    assert manifest.model_id == "comprehensive-v1"
    assert manifest.model_name == "Comprehensive Test"
    assert manifest.model_version == 2
    assert manifest.algorithm_id == "lstm"
    assert manifest.target_role == "generation"
    assert manifest.resolution_minutes == 15
    assert manifest.horizon_steps == 96
    assert manifest.feature_columns == ["f1", "f2", "f3"]
    assert manifest.time_column == "timestamp"
    assert manifest.input_chunk_length == 672
    assert manifest.output_chunk_length == 96
    assert manifest.compatible_engine_version == "0.2.0"

    # v2 structure correctly populated
    assert manifest.training_config.trained_resolution_minutes == 15
    assert manifest.training_config.output_chunk_length == 96
    assert manifest.training_config.input_chunk_length == 672
    assert manifest.training_config.trained_covariates == ["f1", "f2", "f3"]
    assert manifest.training_config.time_column == "timestamp"

    assert manifest.inference_constraints.optional_covariates == ["f1", "f2", "f3"]
