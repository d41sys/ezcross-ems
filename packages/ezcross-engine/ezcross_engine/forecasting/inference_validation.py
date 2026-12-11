"""Experiment configuration validation against model constraints.

Phase 2: Allows experiments to override model manifest defaults at runtime
while ensuring compatibility with model training configuration.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import SupportsIndex, TypedDict

logger = logging.getLogger(__name__)


class InferenceConfigError(ValueError):
    """Raised when experiment config violates model constraints."""


class ValidatedInferenceConfig(TypedDict):
    """Validated runtime inference configuration."""

    horizon_steps: int
    resolution_minutes: int
    covariate_columns: list[str]


def _is_bool(value: object) -> bool:
    if isinstance(value, bool):
        return True
    dtype = getattr(value, "dtype", None)
    return getattr(dtype, "kind", None) == "b"


def _validate_strict_int(value: object, *, name: str) -> int:
    if _is_bool(value) or not isinstance(value, SupportsIndex):
        raise InferenceConfigError(f"{name} must be an integer, got {value!r}")
    return int(value)


def _validate_covariate_list(raw: object, *, name: str) -> list[str]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Iterable):
        raise InferenceConfigError(
            f"{name} must be an iterable of non-empty strings, got {raw!r}"
        )
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise InferenceConfigError(
                f"{name} entries must be non-empty strings, got {item!r}"
            )
        cleaned.append(item)
    return cleaned


def validate_inference_config(
    manifest: object,  # ForecastModelManifest
    experiment_config: Mapping[str, object],
) -> ValidatedInferenceConfig:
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
    if not isinstance(experiment_config, Mapping):
        raise InferenceConfigError("experiment_config must be a mapping")

    model_id = getattr(manifest, "model_id", "<unknown>")
    training = getattr(manifest, "training_config", None)
    constraints = getattr(manifest, "inference_constraints", None)

    # Use v2 structure (auto-migrated for v1 manifests)
    if not training or not constraints:
        raise InferenceConfigError(
            f"Model {model_id} has no inference constraints. "
            "This model may not support flexible inference."
        )

    min_horizon = _validate_strict_int(
        constraints.min_horizon_steps, name="min_horizon_steps"
    )
    if min_horizon < 1:
        raise InferenceConfigError(
            f"Model {model_id} has invalid min_horizon_steps={min_horizon}"
        )
    max_horizon: int | None = None
    if constraints.max_horizon_steps is not None:
        max_horizon = _validate_strict_int(
            constraints.max_horizon_steps, name="max_horizon_steps"
        )
        if max_horizon < min_horizon:
            raise InferenceConfigError(
                f"Model {model_id} has contradictory horizon bounds "
                f"[{min_horizon}, {max_horizon}]"
            )

    min_res: int | None = None
    if constraints.min_resolution_minutes is not None:
        min_res = _validate_strict_int(
            constraints.min_resolution_minutes, name="min_resolution_minutes"
        )
        if min_res < 1:
            raise InferenceConfigError(
                f"Model {model_id} has invalid min_resolution_minutes={min_res}"
            )
    max_res: int | None = None
    if constraints.max_resolution_minutes is not None:
        max_res = _validate_strict_int(
            constraints.max_resolution_minutes, name="max_resolution_minutes"
        )
        if max_res < 1:
            raise InferenceConfigError(
                f"Model {model_id} has invalid max_resolution_minutes={max_res}"
            )
    if min_res is not None and max_res is not None and max_res < min_res:
        raise InferenceConfigError(
            f"Model {model_id} has contradictory resolution bounds "
            f"[{min_res}, {max_res}]"
        )

    trained_horizon = _validate_strict_int(
        training.output_chunk_length, name="output_chunk_length"
    )
    if trained_horizon < 1:
        raise InferenceConfigError(
            f"Model {model_id} has invalid output_chunk_length={trained_horizon}"
        )
    trained_resolution = _validate_strict_int(
        training.trained_resolution_minutes, name="trained_resolution_minutes"
    )
    if trained_resolution < 1:
        raise InferenceConfigError(
            f"Model {model_id} has invalid "
            f"trained_resolution_minutes={trained_resolution}"
        )

    # -------------------------------------------------------------------------
    # 1. Horizon validation
    # -------------------------------------------------------------------------
    requested_horizon_raw = experiment_config.get("horizon_steps")

    if requested_horizon_raw is not None:
        requested_horizon = _validate_strict_int(
            requested_horizon_raw, name="horizon_steps"
        )
        if requested_horizon < min_horizon:
            raise InferenceConfigError(
                f"Model {model_id} requires horizon >= "
                f"{min_horizon} steps, got {requested_horizon}"
            )
        if max_horizon is not None and requested_horizon > max_horizon:
            raise InferenceConfigError(
                f"Model {model_id} supports max horizon "
                f"{max_horizon} steps, got {requested_horizon}"
            )
        validated_horizon = requested_horizon
        if requested_horizon > trained_horizon:
            logger.info(
                f"Model {model_id}: requested horizon {requested_horizon} "
                f"exceeds trained {trained_horizon}. "
                "Using autoregressive roll-forward."
            )
    else:
        validated_horizon = trained_horizon

    # -------------------------------------------------------------------------
    # 2. Resolution validation
    # -------------------------------------------------------------------------
    requested_resolution_raw = experiment_config.get("resolution_minutes")

    if requested_resolution_raw is not None:
        requested_resolution = _validate_strict_int(
            requested_resolution_raw, name="resolution_minutes"
        )
        if requested_resolution <= 0:
            raise InferenceConfigError(
                f"Model {model_id} requires positive resolution_minutes, "
                f"got {requested_resolution}"
            )
        if min_res is not None and requested_resolution < min_res:
            raise InferenceConfigError(
                f"Model {model_id} requires resolution >= "
                f"{min_res}min, got {requested_resolution}min"
            )
        if max_res is not None and requested_resolution > max_res:
            raise InferenceConfigError(
                f"Model {model_id} requires resolution <= "
                f"{max_res}min, got {requested_resolution}min"
            )
        validated_resolution = requested_resolution
        if requested_resolution != trained_resolution:
            logger.warning(
                f"Model {model_id}: requested resolution {requested_resolution}min "
                f"differs from trained {trained_resolution}min. "
                "Data will be resampled (Phase 4 feature)."
            )
    else:
        validated_resolution = trained_resolution

    # -------------------------------------------------------------------------
    # 3. Covariate validation
    # -------------------------------------------------------------------------
    requested_covariates_raw = experiment_config.get("covariate_columns")
    requested_covariates = (
        _validate_covariate_list(requested_covariates_raw, name="covariate_columns")
        if requested_covariates_raw is not None
        else []
    )
    available_covariates = set(constraints.optional_covariates)
    required_covariates = set(constraints.required_covariates)

    if requested_covariates:
        requested_set = set(requested_covariates)
        missing_required = required_covariates - requested_set
        if missing_required:
            raise InferenceConfigError(
                f"Model {model_id} requires covariates: {sorted(missing_required)}"
            )

        allowed_covariates = available_covariates | required_covariates
        unavailable = requested_set - allowed_covariates
        if unavailable:
            logger.warning(
                f"Model {model_id} was not trained on: {sorted(unavailable)}. "
                "These covariates will be ignored."
            )

        validated_covariates = [
            col
            for col in dict.fromkeys(requested_covariates)
            if col in allowed_covariates
        ]

        if len(validated_covariates) < len(training.trained_covariates):
            logger.info(
                f"Model {model_id}: using {len(validated_covariates)} of "
                f"{len(training.trained_covariates)} trained covariates. "
                "Accuracy may be reduced."
            )
    else:
        validated_covariates = list(dict.fromkeys(training.trained_covariates))
        missing_default_required = required_covariates - set(validated_covariates)
        if missing_default_required:
            raise InferenceConfigError(
                f"Model {model_id} requires covariates: "
                f"{sorted(missing_default_required)}"
            )

    return ValidatedInferenceConfig(
        horizon_steps=validated_horizon,
        resolution_minutes=validated_resolution,
        covariate_columns=validated_covariates,
    )
