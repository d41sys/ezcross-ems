"""MLflow experiment tracking service for ML optimization algorithms.

Phase 0: Foundation for experiment tracking, model versioning, and metric logging.
Supports SAC, PPO, QMIX training monitoring and model registry.

Usage:
    from app.services.mlflow_service import mlflow_service

    # Start experiment run
    run_id = mlflow_service.start_run(
        experiment_name="sac_building_optimization",
        run_name="sac_15kwh_battery_2026-07-22"
    )

    # Log training metrics
    mlflow_service.log_metrics(
        run_id=run_id,
        metrics={"episode_reward": 123.4, "loss": 0.05},
        step=100
    )

    # Log hyperparameters
    mlflow_service.log_params(
        run_id=run_id,
        params={"learning_rate": 3e-4, "gamma": 0.99}
    )

    # Register trained model
    model_version = mlflow_service.register_model(
        run_id=run_id,
        model_name="sac_policy",
        model_path="path/to/saved/model.zip"
    )
"""

from __future__ import annotations

import logging
import math
import numbers
import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from app.core.config import settings

logger = logging.getLogger(__name__)


class MLflowUnavailableError(RuntimeError):
    """Raised when MLflow is uninstalled or the tracking backend is unavailable."""


class _FallbackMlflowException(Exception):
    """Placeholder exception used when mlflow is not installed."""


mlflow: Any = None
MlflowClient: Any = None
MlflowException: type[Exception] = _FallbackMlflowException

try:
    import mlflow as _imported_mlflow
    from mlflow.exceptions import MlflowException as _ImportedMlflowException
    from mlflow.tracking import MlflowClient as _ImportedMlflowClient
except ImportError:
    _MLFLOW_IMPORTED = False
else:
    mlflow = _imported_mlflow
    MlflowClient = _ImportedMlflowClient
    MlflowException = _ImportedMlflowException
    _MLFLOW_IMPORTED = True


_ALLOWED_URI_SCHEMES: frozenset[str] = frozenset({"http", "https", "file"})
_ALLOWED_RUN_STATUSES: frozenset[str] = frozenset({"FINISHED", "FAILED", "KILLED"})
_ALLOWED_SORT_ORDERS: frozenset[str] = frozenset({"ASC", "DESC"})
_METRIC_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-/]+$")
_MAX_IDENTIFIER_LENGTH: int = 256


def _contains_control_chars(value: str) -> bool:
    """Return True if value contains ASCII/Unicode control characters."""
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            return True
        if unicodedata.category(ch).startswith("C"):
            return True
    return False


def _validate_non_empty_text(
    value: str,
    *,
    field_name: str,
    allow_spaces: bool = True,
) -> str:
    """Validate an identifier or text label against blank and control characters."""
    if not isinstance(value, str) or not value or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    if value != value.strip():
        raise ValueError(f"{field_name} must not have leading or trailing whitespace")
    if len(value) > _MAX_IDENTIFIER_LENGTH:
        raise ValueError(
            f"{field_name} exceeds maximum length of {_MAX_IDENTIFIER_LENGTH}"
        )
    if _contains_control_chars(value):
        raise ValueError(f"{field_name} must not contain control characters")
    if not allow_spaces and any(ch.isspace() for ch in value):
        raise ValueError(f"{field_name} must not contain whitespace")
    return value


def _validate_tracking_uri(uri: str) -> str:
    """Validate MLflow tracking URI scheme (`http`, `https`, `file`, or safe relative path)."""
    if not isinstance(uri, str) or not uri or not uri.strip():
        raise ValueError("MLflow tracking URI must be a non-empty string")
    if uri != uri.strip() or _contains_control_chars(uri):
        raise ValueError(
            "MLflow tracking URI must not contain control characters or outer whitespace"
        )

    parsed = urlsplit(uri)
    scheme = parsed.scheme.lower()

    if scheme in {"http", "https"}:
        if not parsed.hostname:
            raise ValueError("HTTP(S) MLflow tracking URI must include a hostname")
        # Validate port range / integer syntax if specified
        _ = parsed.port
        return uri

    if scheme == "file":
        if parsed.netloc not in {"", "localhost"}:
            raise ValueError("file:// MLflow tracking URI must not target remote hosts")
        decoded_path = unquote(parsed.path)
        if not decoded_path or _contains_control_chars(decoded_path):
            raise ValueError("file:// MLflow tracking URI must include a valid path")
        if ".." in Path(decoded_path).parts:
            raise ValueError("file:// MLflow tracking URI must not contain '..'")
        return uri

    if scheme == "":
        if parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("Relative MLflow tracking path must not include URI parts")
        if uri.startswith(("/", "\\")) or Path(uri).is_absolute():
            raise ValueError(
                "Schemeless MLflow tracking URI must be a safe relative path"
            )
        if ":" in uri:
            raise ValueError("Relative MLflow tracking path must not contain ':'")
        decoded = unquote(uri)
        if ".." in Path(uri).parts or ".." in Path(decoded).parts:
            raise ValueError("Relative MLflow tracking path must not contain '..'")
        return uri

    raise ValueError(
        f"Unsupported MLflow tracking URI scheme: {scheme!r} "
        f"(allowed: {sorted(_ALLOWED_URI_SCHEMES)} or safe relative path)"
    )


def _sanitize_uri_for_log(uri: str) -> str:
    """Strip credentials, query strings, and fragments before logging a tracking URI."""
    parsed = urlsplit(uri)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        try:
            port = parsed.port
        except ValueError:
            port = None
        port_suffix = f":{port}" if port is not None else ""
        return f"{scheme}://{host}{port_suffix}{parsed.path}"
    if scheme == "file":
        return f"file:{parsed.path}"
    return parsed.path


def _validate_finite_metric_value(value: Any, *, key: str) -> float:
    """Validate that a metric value is a finite, non-bool real number."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"Metric {key!r} must be a finite real number, not bool/other")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Metric {key!r} must be finite (got {numeric!r})")
    return numeric


def _validate_param_value(value: Any, *, key: str) -> Any:
    """Validate a hyperparameter value, rejecting non-finite numbers and control chars."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, numbers.Real):
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError(f"Parameter {key!r} must be finite (got {numeric!r})")
        return value
    if isinstance(value, complex):
        raise ValueError(f"Parameter {key!r} must not be complex")
    if isinstance(value, str):
        if _contains_control_chars(value):
            raise ValueError(f"Parameter {key!r} must not contain control characters")
        return value
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_param_value(item, key=key)
        return value
    if isinstance(value, dict):
        for sub_k, sub_v in value.items():
            _validate_param_value(sub_v, key=f"{key}.{sub_k}")
        return value
    return value


def _validate_local_path(local_path: str | Path, *, field_name: str) -> str:
    """Validate a local filesystem path argument."""
    if not isinstance(local_path, (str, Path)):
        raise ValueError(f"{field_name} must be a string or Path")
    path_str = str(local_path)
    if not path_str or not path_str.strip() or _contains_control_chars(path_str):
        raise ValueError(
            f"{field_name} must be a non-empty path without control characters"
        )
    return path_str


def _validate_artifact_subpath(artifact_path: str | None) -> str | None:
    """Validate optional MLflow artifact subdirectory path."""
    if artifact_path is None:
        return None
    validated = _validate_non_empty_text(
        artifact_path, field_name="artifact_path", allow_spaces=False
    )
    if validated.startswith(("/", "\\")) or Path(validated).is_absolute():
        raise ValueError("artifact_path must be a relative path")
    if ".." in Path(validated).parts:
        raise ValueError("artifact_path must not contain '..'")
    return validated


def _validate_metric_name(metric: str) -> str:
    """Validate a metric identifier for logging or search_runs order_by."""
    validated = _validate_non_empty_text(
        metric, field_name="metric", allow_spaces=False
    )
    if not _METRIC_NAME_RE.fullmatch(validated):
        raise ValueError(
            f"metric {metric!r} contains disallowed characters for MLflow queries"
        )
    return validated


class MLflowService:
    """MLflow experiment tracking and model registry service."""

    def __init__(self) -> None:
        """Initialize MLflow with tracking URI and experiment name."""
        # Use local file-based tracking for Phase 0
        # Production: switch to remote MLflow server
        raw_uri = getattr(settings, "MLFLOW_TRACKING_URI", "file:./mlruns")
        tracking_uri = _validate_tracking_uri(raw_uri)
        self._tracking_uri: str = tracking_uri
        self.client: Any = None
        self._available: bool = False

        if mlflow is None or MlflowClient is None:
            logger.warning(
                "MLflow is not installed; experiment tracking is unavailable"
            )
            return

        safe_uri = _sanitize_uri_for_log(tracking_uri)
        try:
            mlflow.set_tracking_uri(tracking_uri)
            self.client = MlflowClient()
            self._available = True
            logger.info("MLflow initialized with tracking_uri=%s", safe_uri)
        except (MlflowException, OSError) as exc:
            logger.warning(
                "Failed to initialize MLflow tracking backend at %s (%s)",
                safe_uri,
                type(exc).__name__,
            )

    @property
    def is_available(self) -> bool:
        """Return True when MLflow is installed and initialized."""
        return mlflow is not None and self._available

    def _require_mlflow(self) -> Any:
        """Return the MLflow module or raise MLflowUnavailableError."""
        if mlflow is None:
            raise MLflowUnavailableError("MLflow is not installed")
        if not self._available:
            raise MLflowUnavailableError("MLflow tracking backend is unavailable")
        return mlflow

    def start_run(
        self,
        experiment_name: str,
        run_name: str | None = None,
        tags: dict[str, str] | None = None,
    ) -> str:
        """Start a new MLflow run for experiment tracking.

        Args:
            experiment_name: Name of the experiment (e.g., "sac_building_optimization")
            run_name: Optional human-readable run name
            tags: Optional tags for filtering/grouping runs

        Returns:
            run_id: Unique identifier for this run
        """
        validated_exp = _validate_non_empty_text(
            experiment_name, field_name="experiment_name"
        )
        validated_run_name = (
            _validate_non_empty_text(run_name, field_name="run_name")
            if run_name is not None
            else None
        )
        validated_tags: dict[str, str] | None = None
        if tags is not None:
            if not isinstance(tags, dict):
                raise ValueError("tags must be a dictionary of strings")
            validated_tags = {}
            for tag_key, tag_val in tags.items():
                clean_k = _validate_non_empty_text(
                    tag_key, field_name="tag key", allow_spaces=False
                )
                if not isinstance(tag_val, str) or _contains_control_chars(tag_val):
                    raise ValueError(
                        f"Tag value for {clean_k!r} must be a string without control characters"
                    )
                validated_tags[clean_k] = tag_val

        mlflow_mod = self._require_mlflow()

        # Create experiment if it doesn't exist
        try:
            experiment = mlflow_mod.get_experiment_by_name(validated_exp)
            if experiment is None:
                experiment_id = mlflow_mod.create_experiment(validated_exp)
            else:
                experiment_id = experiment.experiment_id
        except (MlflowException, OSError) as exc:
            logger.warning(
                "Failed to get/create experiment %s (%s). Using default.",
                validated_exp,
                type(exc).__name__,
            )
            experiment_id = "0"  # Default experiment

        # Start run
        try:
            run = mlflow_mod.start_run(
                experiment_id=experiment_id,
                run_name=validated_run_name,
                tags=validated_tags,
            )
        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to start MLflow run for experiment %s (%s)",
                validated_exp,
                type(exc).__name__,
            )
            raise MLflowUnavailableError(
                f"Failed to start MLflow run ({type(exc).__name__})"
            ) from exc

        run_id = str(run.info.run_id)

        logger.info(
            "Started MLflow run: experiment=%s run_id=%s run_name=%s",
            validated_exp,
            run_id,
            validated_run_name,
        )

        return run_id

    def log_params(
        self,
        run_id: str,
        params: dict[str, Any],
    ) -> None:
        """Log hyperparameters for a run.

        Args:
            run_id: MLflow run identifier
            params: Dictionary of parameter names and values
        """
        validated_run_id = _validate_non_empty_text(
            run_id, field_name="run_id", allow_spaces=False
        )
        if not isinstance(params, dict):
            raise ValueError("params must be a dictionary")

        validated_params: dict[str, Any] = {}
        for key, value in params.items():
            clean_key = _validate_non_empty_text(
                key, field_name="param key", allow_spaces=False
            )
            validated_params[clean_key] = _validate_param_value(value, key=clean_key)

        mlflow_mod = self._require_mlflow()

        try:
            with mlflow_mod.start_run(run_id=validated_run_id):
                for key, value in validated_params.items():
                    mlflow_mod.log_param(key, value)
        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to log params for run %s (%s)",
                validated_run_id,
                type(exc).__name__,
            )
            raise MLflowUnavailableError(
                f"Failed to log params ({type(exc).__name__})"
            ) from exc

        logger.debug(
            "Logged %d params for run %s", len(validated_params), validated_run_id
        )

    def log_metrics(
        self,
        run_id: str,
        metrics: dict[str, float],
        step: int | None = None,
    ) -> None:
        """Log metrics for a run at a specific step.

        Args:
            run_id: MLflow run identifier
            metrics: Dictionary of metric names and values
            step: Optional step number (e.g., training episode, epoch)
        """
        validated_run_id = _validate_non_empty_text(
            run_id, field_name="run_id", allow_spaces=False
        )
        if step is not None:
            if isinstance(step, bool) or not isinstance(step, int) or step < 0:
                raise ValueError("step must be a non-negative integer")
        if not isinstance(metrics, dict):
            raise ValueError("metrics must be a dictionary")

        validated_metrics: dict[str, float] = {}
        for key, value in metrics.items():
            clean_key = _validate_metric_name(key)
            validated_metrics[clean_key] = _validate_finite_metric_value(
                value, key=clean_key
            )

        mlflow_mod = self._require_mlflow()

        try:
            with mlflow_mod.start_run(run_id=validated_run_id):
                for key, value in validated_metrics.items():
                    mlflow_mod.log_metric(key, value, step=step)
        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to log metrics for run %s (%s)",
                validated_run_id,
                type(exc).__name__,
            )
            raise MLflowUnavailableError(
                f"Failed to log metrics ({type(exc).__name__})"
            ) from exc

        logger.debug(
            "Logged %d metrics for run %s at step %s",
            len(validated_metrics),
            validated_run_id,
            step,
        )

    def log_artifact(
        self,
        run_id: str,
        local_path: str | Path,
        artifact_path: str | None = None,
    ) -> None:
        """Log an artifact (file) for a run.

        Args:
            run_id: MLflow run identifier
            local_path: Path to local file to upload
            artifact_path: Optional subdirectory within run's artifact directory
        """
        validated_run_id = _validate_non_empty_text(
            run_id, field_name="run_id", allow_spaces=False
        )
        validated_local = _validate_local_path(local_path, field_name="local_path")
        validated_subpath = _validate_artifact_subpath(artifact_path)

        mlflow_mod = self._require_mlflow()

        try:
            with mlflow_mod.start_run(run_id=validated_run_id):
                mlflow_mod.log_artifact(validated_local, validated_subpath)
        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to log artifact for run %s (%s)",
                validated_run_id,
                type(exc).__name__,
            )
            raise MLflowUnavailableError(
                f"Failed to log artifact ({type(exc).__name__})"
            ) from exc

        logger.info(
            "Logged artifact %s for run %s",
            Path(validated_local).name,
            validated_run_id,
        )

    def end_run(self, run_id: str, status: str = "FINISHED") -> None:
        """End an MLflow run.

        Args:
            run_id: MLflow run identifier
            status: Run status ("FINISHED", "FAILED", "KILLED")
        """
        validated_run_id = _validate_non_empty_text(
            run_id, field_name="run_id", allow_spaces=False
        )
        if not isinstance(status, str) or status not in _ALLOWED_RUN_STATUSES:
            raise ValueError(f"status must be one of {sorted(_ALLOWED_RUN_STATUSES)}")

        mlflow_mod = self._require_mlflow()

        try:
            with mlflow_mod.start_run(run_id=validated_run_id):
                mlflow_mod.end_run(status=status)
        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to end MLflow run %s (%s)",
                validated_run_id,
                type(exc).__name__,
            )
            raise MLflowUnavailableError(
                f"Failed to end MLflow run ({type(exc).__name__})"
            ) from exc

        logger.info("Ended MLflow run %s with status %s", validated_run_id, status)

    def register_model(
        self,
        run_id: str,
        model_name: str,
        model_path: str | Path,
    ) -> str:
        """Register a trained model in the MLflow Model Registry.

        Args:
            run_id: MLflow run identifier
            model_name: Name for the registered model (e.g., "sac_policy")
            model_path: Path to saved model file

        Returns:
            model_version: Version string of registered model
        """
        validated_run_id = _validate_non_empty_text(
            run_id, field_name="run_id", allow_spaces=False
        )
        validated_model_name = _validate_non_empty_text(
            model_name, field_name="model_name"
        )
        validated_model_path = _validate_local_path(model_path, field_name="model_path")

        mlflow_mod = self._require_mlflow()

        # Log model as artifact first, then register
        try:
            with mlflow_mod.start_run(run_id=validated_run_id):
                mlflow_mod.log_artifact(validated_model_path, "model")
                artifact_uri = mlflow_mod.get_artifact_uri("model")

            result = mlflow_mod.register_model(
                model_uri=artifact_uri,
                name=validated_model_name,
            )
            model_version = str(result.version)

            logger.info(
                "Registered model %s version %s from run %s",
                validated_model_name,
                model_version,
                validated_run_id,
            )

            return model_version

        except (MlflowException, OSError) as exc:
            logger.error(
                "Failed to register model %s (%s)",
                validated_model_name,
                type(exc).__name__,
            )
            raise

    def get_best_run(
        self,
        experiment_name: str,
        metric: str = "episode_reward_mean",
        order: str = "DESC",
    ) -> dict[str, Any] | None:
        """Get the best run from an experiment based on a metric.

        Args:
            experiment_name: Name of the experiment
            metric: Metric to sort by (e.g., "episode_reward_mean")
            order: Sort order ("DESC" or "ASC")

        Returns:
            Dictionary with run_id, metrics, params, or None if no runs found
        """
        validated_exp = _validate_non_empty_text(
            experiment_name, field_name="experiment_name"
        )
        validated_metric = _validate_metric_name(metric)
        if not isinstance(order, str) or order not in _ALLOWED_SORT_ORDERS:
            raise ValueError(f"order must be one of {sorted(_ALLOWED_SORT_ORDERS)}")

        if not self.is_available:
            logger.warning(
                "MLflow unavailable; cannot query best run for experiment %s",
                validated_exp,
            )
            return None

        try:
            experiment = mlflow.get_experiment_by_name(validated_exp)
            if experiment is None:
                logger.warning("Experiment %s not found", validated_exp)
                return None

            runs = mlflow.search_runs(
                experiment_ids=[experiment.experiment_id],
                order_by=[f"metrics.{validated_metric} {order}"],
                max_results=1,
            )
        except (MlflowException, OSError) as exc:
            logger.warning(
                "Failed to query best run for experiment %s (%s)",
                validated_exp,
                type(exc).__name__,
            )
            return None

        if isinstance(runs, list):
            logger.warning("Unexpected list return from search_runs")
            return None

        if runs.empty:
            logger.warning("No runs found for experiment %s", validated_exp)
            return None

        best_run = runs.iloc[0]

        return {
            "run_id": best_run["run_id"],
            "metrics": {
                k.removeprefix("metrics."): v
                for k, v in best_run.items()
                if k.startswith("metrics.")
            },
            "params": {
                k.removeprefix("params."): v
                for k, v in best_run.items()
                if k.startswith("params.")
            },
        }


# Global singleton instance
mlflow_service = MLflowService()
