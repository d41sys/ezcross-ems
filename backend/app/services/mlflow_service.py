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
from pathlib import Path
from typing import Any

import mlflow
from mlflow.tracking import MlflowClient

from app.core.config import settings

logger = logging.getLogger(__name__)


class MLflowService:
    """MLflow experiment tracking and model registry service."""

    def __init__(self) -> None:
        """Initialize MLflow with tracking URI and experiment name."""
        # Use local file-based tracking for Phase 0
        # Production: switch to remote MLflow server
        tracking_uri = getattr(settings, "MLFLOW_TRACKING_URI", "file:./mlruns")
        mlflow.set_tracking_uri(tracking_uri)
        self.client = MlflowClient()
        logger.info("MLflow initialized with tracking_uri=%s", tracking_uri)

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
        # Create experiment if it doesn't exist
        try:
            experiment = mlflow.get_experiment_by_name(experiment_name)
            if experiment is None:
                experiment_id = mlflow.create_experiment(experiment_name)
            else:
                experiment_id = experiment.experiment_id
        except Exception as exc:
            logger.warning(
                "Failed to get/create experiment %s: %s. Using default.",
                experiment_name,
                exc,
            )
            experiment_id = "0"  # Default experiment

        # Start run
        run = mlflow.start_run(
            experiment_id=experiment_id,
            run_name=run_name,
            tags=tags,
        )

        run_id = str(run.info.run_id)

        logger.info(
            "Started MLflow run: experiment=%s run_id=%s run_name=%s",
            experiment_name,
            run_id,
            run_name,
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
        with mlflow.start_run(run_id=run_id):
            for key, value in params.items():
                mlflow.log_param(key, value)

        logger.debug("Logged %d params for run %s", len(params), run_id)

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
        with mlflow.start_run(run_id=run_id):
            for key, value in metrics.items():
                mlflow.log_metric(key, value, step=step)

        logger.debug(
            "Logged %d metrics for run %s at step %s",
            len(metrics),
            run_id,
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
        with mlflow.start_run(run_id=run_id):
            mlflow.log_artifact(str(local_path), artifact_path)

        logger.info("Logged artifact %s for run %s", local_path, run_id)

    def end_run(self, run_id: str, status: str = "FINISHED") -> None:
        """End an MLflow run.

        Args:
            run_id: MLflow run identifier
            status: Run status ("FINISHED", "FAILED", "KILLED")
        """
        with mlflow.start_run(run_id=run_id):
            mlflow.end_run(status=status)

        logger.info("Ended MLflow run %s with status %s", run_id, status)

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
        # Log model as artifact first
        with mlflow.start_run(run_id=run_id):
            mlflow.log_artifact(str(model_path), "model")
            artifact_uri = mlflow.get_artifact_uri("model")

        # Register model
        try:
            result = mlflow.register_model(
                model_uri=artifact_uri,
                name=model_name,
            )
            model_version = result.version

            logger.info(
                "Registered model %s version %s from run %s",
                model_name,
                model_version,
                run_id,
            )

            return str(model_version)

        except Exception as exc:
            logger.error(
                "Failed to register model %s: %s",
                model_name,
                exc,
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
        experiment = mlflow.get_experiment_by_name(experiment_name)
        if experiment is None:
            logger.warning("Experiment %s not found", experiment_name)
            return None

        runs = mlflow.search_runs(
            experiment_ids=[experiment.experiment_id],
            order_by=[f"metrics.{metric} {order}"],
            max_results=1,
        )

        if not isinstance(runs, list) and runs.empty:
            logger.warning("No runs found for experiment %s", experiment_name)
            return None

        if isinstance(runs, list):
            logger.warning("Unexpected list return from search_runs")
            return None

        best_run = runs.iloc[0]

        return {
            "run_id": best_run["run_id"],
            "metrics": {
                k.replace("metrics.", ""): v
                for k, v in best_run.items()
                if k.startswith("metrics.")
            },
            "params": {
                k.replace("params.", ""): v
                for k, v in best_run.items()
                if k.startswith("params.")
            },
        }


# Global singleton instance
mlflow_service = MLflowService()
