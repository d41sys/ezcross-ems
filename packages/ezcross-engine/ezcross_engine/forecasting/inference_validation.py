"""Experiment configuration validation against model constraints.

Phase 2: Allows experiments to override model manifest defaults at runtime
while ensuring compatibility with model training configuration.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class InferenceConfigError(ValueError):
    """Raised when experiment config violates model constraints."""


def validate_inference_config(
    manifest: Any,  # ForecastModelManifest
    experiment_config: dict[str, Any],
) -> dict[str, Any]:
    """Validate experiment config against model constraints.

    Returns validated config dict with experiment overrides applied.
    Raises InferenceConfigError if experiment violates model constraints.

    Args:
        manifest: Model manifest with training_config and inference_constraints
        experiment_config: Runtime parameters from experiment
            - horizon_steps (optional): Requested forecast horizon
            - resolution_minutes (optional): Requested temporal resolution
            - covariate_columns (optional): Requested covariate subset

    Returns:
        Validated config dict with:
            - horizon_steps: From experiment or training default
            - resolution_minutes: From experiment or training default
            - covariate_columns: Validated subset of trained covariates

    Example:
        >>> manifest = load_forecast_model("innova-tide-load-v1").manifest
        >>> experiment = {"horizon_steps": 168, "covariate_columns": ["temperature_2m"]}
        >>> validated = validate_inference_config(manifest, experiment)
        >>> validated["horizon_steps"]
        168
    """
    # Use v2 structure (auto-migrated for v1 manifests)
    if not manifest.training_config or not manifest.inference_constraints:
        raise InferenceConfigError(
            f"Model {manifest.model_id} has no inference constraints. "
            "This model may not support flexible inference."
        )

    training = manifest.training_config
    constraints = manifest.inference_constraints
    validated: dict[str, Any] = {}

    # -------------------------------------------------------------------------
    # 1. Horizon validation
    # -------------------------------------------------------------------------
    requested_horizon = experiment_config.get("horizon_steps")

    if requested_horizon is not None:
        # Check min bound
        if requested_horizon < constraints.min_horizon_steps:
            raise InferenceConfigError(
                f"Model {manifest.model_id} requires horizon >= "
                f"{constraints.min_horizon_steps} steps, got {requested_horizon}"
            )

        # Check max bound (if set)
        if constraints.max_horizon_steps is not None:
            if requested_horizon > constraints.max_horizon_steps:
                raise InferenceConfigError(
                    f"Model {manifest.model_id} supports max horizon "
                    f"{constraints.max_horizon_steps} steps, got {requested_horizon}"
                )

        validated["horizon_steps"] = requested_horizon

        # Warn if exceeding trained horizon (autoregression)
        if requested_horizon > training.output_chunk_length:
            logger.info(
                f"Model {manifest.model_id}: requested horizon {requested_horizon} "
                f"exceeds trained {training.output_chunk_length}. "
                "Using autoregressive roll-forward."
            )
    else:
        # Default to trained horizon
        validated["horizon_steps"] = training.output_chunk_length

    # -------------------------------------------------------------------------
    # 2. Resolution validation
    # -------------------------------------------------------------------------
    requested_resolution = experiment_config.get("resolution_minutes")

    if requested_resolution is not None:
        # Check min bound
        if (
            constraints.min_resolution_minutes is not None
            and requested_resolution < constraints.min_resolution_minutes
        ):
            raise InferenceConfigError(
                f"Model {manifest.model_id} requires resolution >= "
                f"{constraints.min_resolution_minutes}min, got {requested_resolution}min"
            )

        # Check max bound
        if (
            constraints.max_resolution_minutes is not None
            and requested_resolution > constraints.max_resolution_minutes
        ):
            raise InferenceConfigError(
                f"Model {manifest.model_id} requires resolution <= "
                f"{constraints.max_resolution_minutes}min, got {requested_resolution}min"
            )

        validated["resolution_minutes"] = requested_resolution

        # Warn if differs from trained resolution
        if requested_resolution != training.trained_resolution_minutes:
            logger.warning(
                f"Model {manifest.model_id}: requested resolution {requested_resolution}min "
                f"differs from trained {training.trained_resolution_minutes}min. "
                "Data will be resampled (Phase 4 feature)."
            )
    else:
        # Default to trained resolution
        validated["resolution_minutes"] = training.trained_resolution_minutes

    # -------------------------------------------------------------------------
    # 3. Covariate validation
    # -------------------------------------------------------------------------
    requested_covariates = experiment_config.get("covariate_columns", [])
    available_covariates = set(constraints.optional_covariates)
    required_covariates = set(constraints.required_covariates)

    if requested_covariates:
        requested_set = set(requested_covariates)

        # Check required covariates present
        missing_required = required_covariates - requested_set
        if missing_required:
            raise InferenceConfigError(
                f"Model {manifest.model_id} requires covariates: {sorted(missing_required)}"
            )

        # Warn about unavailable covariates
        unavailable = requested_set - available_covariates - required_covariates
        if unavailable:
            logger.warning(
                f"Model {manifest.model_id} was not trained on: {sorted(unavailable)}. "
                "These covariates will be ignored."
            )

        # Use only covariates the model knows
        validated_covariates = list(
            requested_set & (available_covariates | required_covariates)
        )
        validated["covariate_columns"] = validated_covariates

        # Warn if using fewer features
        if len(validated_covariates) < len(training.trained_covariates):
            logger.info(
                f"Model {manifest.model_id}: using {len(validated_covariates)} of "
                f"{len(training.trained_covariates)} trained covariates. "
                "Accuracy may be reduced."
            )
    else:
        # Default to all trained covariates
        validated["covariate_columns"] = list(training.trained_covariates)

    return validated
