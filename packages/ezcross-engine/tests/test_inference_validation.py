"""Tests for inference config validation (Phase 2)."""

from __future__ import annotations

from datetime import datetime

import pytest

from ezcross_engine.forecasting.inference_validation import (
    InferenceConfigError,
    validate_inference_config,
)
from ezcross_engine.forecasting.models import (
    ForecastModelManifest,
    InferenceConstraints,
    TrainingConfig,
)


def _make_manifest(
    *,
    trained_resolution: int = 60,
    output_chunk: int = 24,
    trained_covariates: list[str] | None = None,
    min_resolution: int | None = None,
    max_resolution: int | None = None,
    max_horizon: int | None = None,
    required_covariates: list[str] | None = None,
    optional_covariates: list[str] | None = None,
) -> ForecastModelManifest:
    """Helper to build manifest for testing."""
    if trained_covariates is None:
        trained_covariates = ["temp", "humidity"]
    if optional_covariates is None:
        optional_covariates = trained_covariates

    return ForecastModelManifest(
        model_id="test-model",
        model_name="Test Model",
        model_version=1,
        algorithm_id="tide",
        target_role="load",
        created_at=datetime.now(),
        artifact="model.pkl",
        artifact_sha256="a" * 64,
        training_config=TrainingConfig(
            input_chunk_length=168,
            output_chunk_length=output_chunk,
            trained_resolution_minutes=trained_resolution,
            trained_covariates=trained_covariates,
        ),
        inference_constraints=InferenceConstraints(
            min_resolution_minutes=min_resolution or trained_resolution,
            max_resolution_minutes=max_resolution or trained_resolution,
            max_horizon_steps=max_horizon,
            required_covariates=required_covariates or [],
            optional_covariates=optional_covariates,
        ),
    )


def test_experiment_horizon_overrides_manifest_default() -> None:
    """Experiment horizon should override manifest training default."""
    manifest = _make_manifest(output_chunk=24, max_horizon=None)
    experiment = {"horizon_steps": 168}

    validated = validate_inference_config(manifest, experiment)

    assert validated["horizon_steps"] == 168


def test_defaults_to_trained_horizon_when_not_specified() -> None:
    """Should default to trained horizon when experiment doesn't specify."""
    manifest = _make_manifest(output_chunk=24)
    experiment = {}

    validated = validate_inference_config(manifest, experiment)

    assert validated["horizon_steps"] == 24


def test_rejects_horizon_below_minimum() -> None:
    """Should reject horizon below min_horizon_steps."""
    manifest = _make_manifest(output_chunk=24)
    experiment = {"horizon_steps": 0}

    with pytest.raises(InferenceConfigError, match="requires horizon >= 1"):
        validate_inference_config(manifest, experiment)


def test_rejects_horizon_above_maximum() -> None:
    """Should reject horizon above max_horizon_steps when set."""
    manifest = _make_manifest(output_chunk=24, max_horizon=100)
    experiment = {"horizon_steps": 200}

    with pytest.raises(InferenceConfigError, match="supports max horizon 100"):
        validate_inference_config(manifest, experiment)


def test_allows_unlimited_horizon_when_max_is_null() -> None:
    """Should allow any horizon when max_horizon_steps is None."""
    manifest = _make_manifest(output_chunk=24, max_horizon=None)
    experiment = {"horizon_steps": 1000}

    validated = validate_inference_config(manifest, experiment)

    assert validated["horizon_steps"] == 1000


def test_experiment_resolution_overrides_manifest_default() -> None:
    """Experiment resolution should override manifest training default."""
    manifest = _make_manifest(
        trained_resolution=60, min_resolution=15, max_resolution=120
    )
    experiment = {"resolution_minutes": 30}

    validated = validate_inference_config(manifest, experiment)

    assert validated["resolution_minutes"] == 30


def test_defaults_to_trained_resolution_when_not_specified() -> None:
    """Should default to trained resolution when experiment doesn't specify."""
    manifest = _make_manifest(trained_resolution=60)
    experiment = {}

    validated = validate_inference_config(manifest, experiment)

    assert validated["resolution_minutes"] == 60


def test_rejects_resolution_below_minimum() -> None:
    """Should reject resolution below min_resolution_minutes."""
    manifest = _make_manifest(trained_resolution=60, min_resolution=30)
    experiment = {"resolution_minutes": 15}

    with pytest.raises(InferenceConfigError, match="requires resolution >= 30"):
        validate_inference_config(manifest, experiment)


def test_rejects_resolution_above_maximum() -> None:
    """Should reject resolution above max_resolution_minutes."""
    manifest = _make_manifest(trained_resolution=60, max_resolution=120)
    experiment = {"resolution_minutes": 240}

    with pytest.raises(InferenceConfigError, match="requires resolution <= 120"):
        validate_inference_config(manifest, experiment)


def test_experiment_covariates_subset_of_trained() -> None:
    """Should allow experiment to select subset of trained covariates."""
    manifest = _make_manifest(
        trained_covariates=["temp", "humidity", "wind"],
        optional_covariates=["temp", "humidity", "wind"],
    )
    experiment = {"covariate_columns": ["temp"]}

    validated = validate_inference_config(manifest, experiment)

    assert validated["covariate_columns"] == ["temp"]


def test_defaults_to_all_trained_covariates_when_not_specified() -> None:
    """Should default to all trained covariates when experiment doesn't specify."""
    manifest = _make_manifest(trained_covariates=["temp", "humidity"])
    experiment = {}

    validated = validate_inference_config(manifest, experiment)

    assert set(validated["covariate_columns"]) == {"temp", "humidity"}


def test_filters_out_unavailable_covariates() -> None:
    """Should filter out covariates model wasn't trained on."""
    manifest = _make_manifest(
        trained_covariates=["temp", "humidity"],
        optional_covariates=["temp", "humidity"],
    )
    experiment = {"covariate_columns": ["temp", "wind_speed"]}

    validated = validate_inference_config(manifest, experiment)

    assert validated["covariate_columns"] == ["temp"]


def test_rejects_when_required_covariates_missing() -> None:
    """Should reject when required covariates are missing."""
    manifest = _make_manifest(
        trained_covariates=["temp", "humidity"],
        required_covariates=["temp"],
        optional_covariates=["humidity"],
    )
    experiment = {"covariate_columns": ["humidity"]}

    with pytest.raises(InferenceConfigError, match="requires covariates:.*temp"):
        validate_inference_config(manifest, experiment)


def test_validates_all_three_dimensions_together() -> None:
    """Should validate horizon + resolution + covariates in one pass."""
    manifest = _make_manifest(
        output_chunk=24,
        trained_resolution=60,
        trained_covariates=["temp", "humidity", "wind"],
        min_resolution=30,
        max_resolution=120,
        max_horizon=None,
        optional_covariates=["temp", "humidity", "wind"],
    )
    experiment = {
        "horizon_steps": 168,
        "resolution_minutes": 30,
        "covariate_columns": ["temp"],
    }

    validated = validate_inference_config(manifest, experiment)

    assert validated["horizon_steps"] == 168
    assert validated["resolution_minutes"] == 30
    assert validated["covariate_columns"] == ["temp"]


def test_raises_error_when_manifest_has_no_v2_structure() -> None:
    """Should raise error for manifests without training_config/inference_constraints."""
    manifest = ForecastModelManifest(
        model_id="old-model",
        model_name="Old Model",
        model_version=1,
        algorithm_id="tide",
        target_role="load",
        created_at=datetime.now(),
        artifact="model.pkl",
        artifact_sha256="a" * 64,
        resolution_minutes=60,
        horizon_steps=24,
    )

    with pytest.raises(InferenceConfigError, match="has no inference constraints"):
        validate_inference_config(manifest, {})
