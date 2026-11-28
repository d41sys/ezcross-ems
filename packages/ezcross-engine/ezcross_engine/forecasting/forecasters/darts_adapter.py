"""Adapter that runs inference with a registry-loaded model artifact.

The artifact is whatever ``load_forecast_model`` unpickled. We treat it
duck-typed: a Darts-style model is run through ``historical_forecasts``, one
forecast per scheduled block (issue window). If the
artifact is not a usable predictor, or Darts is unavailable, or inference
raises, we fall back to the seasonal-naive forecast so the workflow never
crashes — manifest metadata is still surfaced upstream.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    ForecastResult,
)
from ezcross_engine.forecasting.forecasters.residual_bands import (
    residual_quantile_bands,
)
from ezcross_engine.forecasting.forecasters.seasonal_naive import (
    SeasonalNaiveForecaster,
)

logger = logging.getLogger(__name__)


def is_predictable(artifact: Any) -> bool:  # noqa: ANN401 — duck-typed artifact
    """Return True when the artifact looks like a Darts-style predictor."""
    return callable(getattr(artifact, "predict", None))


class ArtifactForecaster:
    """Run a pre-trained registry artifact in inference-only mode."""

    supports_quantiles = True

    def __init__(
        self,
        artifact: Any,  # noqa: ANN401
        *,
        algorithm_id: str,
        manifest: Any = None,  # noqa: ANN401
    ) -> None:
        self.name = algorithm_id
        self._artifact = artifact
        self._manifest = manifest

    def predict(self, ctx: ForecastContext) -> ForecastResult:
        try:
            return self._predict_with_artifact(ctx)
        except Exception as exc:  # noqa: BLE001 — inference must never crash the run
            logger.warning(
                "Artifact inference for %r failed (%s); falling back to "
                "seasonal-naive point forecast.",
                self.name,
                exc,
            )
            return self._fallback(ctx, reason=str(exc))

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------
    def _predict_with_artifact(self, ctx: ForecastContext) -> ForecastResult:
        # PyTorch environment is configured at app startup (see backend/app/main.py)
        # to prevent MPS/CUDA errors across all inference calls.

        import torch

        torch.backends.mps.is_built = lambda: False
        torch.set_default_device("cpu")

        from darts import TimeSeries  # local import: optional [darts] extra
        from darts.dataprocessing.transformers import Scaler
        import pandas as pd
        import logging

        logger = logging.getLogger(__name__)

        # Move model to CPU explicitly
        if hasattr(self._artifact, "model") and self._artifact.model is not None:
            try:
                self._artifact.model.to("cpu")
                # Also move any trainer to CPU
                if (
                    hasattr(self._artifact, "trainer")
                    and self._artifact.trainer is not None
                ):
                    self._artifact.trainer.model.to("cpu")
                logger.info("[Darts] Moved model to CPU")
            except Exception as e:
                logger.warning(f"[Darts] Could not move model to CPU: {e}")

        # Force the PyTorch-Lightning Trainer used by historical_forecasts onto
        # CPU. Without this, Lightning auto-detects MPS/CUDA at predict time and
        # crashes on Mac (MPS can't convert float64). Overriding trainer_params
        # makes inference run on every platform, not just Linux.
        try:
            existing = getattr(self._artifact, "trainer_params", None) or {}
            self._artifact.trainer_params = {
                **existing,
                "accelerator": "cpu",
                "devices": 1,
            }
            logger.info("[Darts] Forced trainer accelerator to CPU")
        except Exception as e:
            logger.warning(f"[Darts] Could not override trainer_params: {e}")

        logger.info("[Darts] ========== SCALING ENABLED ==========")

        full_values = list(ctx.values)

        # Convert resolution_minutes to pandas frequency string
        freq = f"{ctx.resolution_minutes}min" if ctx.resolution_minutes else None

        # Anchor the datetime index on the dataset's real first timestamp when
        # available. The notebook uses real timestamps (2024-01-01); a fabricated
        # start would feed wrong calendar features to any datetime add_encoders.
        if ctx.start_timestamp:
            start_date = pd.Timestamp(ctx.start_timestamp)
        else:
            start_date = pd.Timestamp("2020-01-01 00:00:00")

        # Create TimeSeries for full dataset (train + validation)
        full_time_index = pd.date_range(
            start=start_date, periods=len(full_values), freq=freq
        )
        full_series = TimeSeries.from_times_and_values(
            full_time_index, _as_2d(full_values)
        )
        # The forecast schedule (and so the covariates) may run past the last target row.
        schedule_length = max(
            [
                len(full_values),
                *(origin + steps for origin, steps in ctx.blocks()),
                *(len(series) for series in ctx.covariates.values()),
            ]
        )
        covariate_index = pd.date_range(
            start=start_date, periods=schedule_length, freq=freq
        )

        # CRITICAL: Scale the series using Scaler(global_fit=True)
        # Pre-trained models expect scaled inputs matching their training data
        logger.info("[Darts] Scaling target series with Scaler(global_fit=True)")
        target_scaler = Scaler(global_fit=True)

        # Fit scaler on training portion only
        train_series = full_series[: ctx.train_rows]
        target_scaler.fit(train_series)

        # Transform the full series (needed for rolling forecasts)
        full_series_scaled = target_scaler.transform(full_series)

        # History for inference is the scaled training data
        history = full_series_scaled[: ctx.train_rows]
        logger.info(
            f"[Darts] Scaled target: train_rows={ctx.train_rows}, full_length={len(full_series_scaled)}"
        )

        # Build covariate TimeSeries if covariates are provided
        # Determine the covariate column order the model expects
        # (priority: explicit context order > manifest feature_columns > provided).
        # This is resolved before the build guard so that a model trained WITH
        # covariates still gets a full-width matrix even when the dataset supplied
        # none — every missing column is padded below.
        if ctx.covariate_order:
            expected_order = list(ctx.covariate_order)
        elif self._manifest and getattr(self._manifest, "feature_columns", None):
            expected_order = list(self._manifest.feature_columns)
        else:
            expected_order = list(ctx.covariates.keys())

        future_covariates = None
        # Build covariates when either the dataset provided some, or the model was
        # trained to expect a fixed set (expected_order). The latter is what lets
        # inference run with any subset — including zero — of the trained columns.
        if ctx.covariates or expected_order:
            logger.info(
                f"[Darts] Building future_covariates: {len(ctx.covariates)} provided, "
                f"{len(expected_order)} expected by model"
            )
            logger.info(f"[Darts] Covariate order: {expected_order}")
            logger.info(f"[Darts] Provided covariates: {list(ctx.covariates.keys())}")

            # A trained neural model has a fixed-width covariate input layer, so
            # Darts requires exactly len(expected_order) components. When the
            # dataset lacks some trained covariates, pad them with a neutral
            # constant (0.0) instead of dropping the column: after Scaler fitting
            # a constant column collapses to a flat value and adds no signal, so
            # the model runs on whatever real covariates exist and treats the
            # rest as absent. This lets inference proceed with any subset of the
            # trained covariates rather than failing on component-count mismatch.
            series_length = len(covariate_index)
            missing = [col for col in expected_order if col not in ctx.covariates]
            if missing:
                logger.warning(
                    f"[Darts] Padding {len(missing)} missing trained covariate(s) "
                    f"with neutral constant so inference can run: {missing}"
                )

            # Build DataFrame with all expected columns, in the trained order.
            # Missing columns are padded so the matrix width always matches the
            # model's trained covariate count.
            covariate_data = {}
            for col in expected_order:
                if col in ctx.covariates:
                    # Rows past a covariate's end hold its last known value.
                    series = list(ctx.covariates[col])
                    covariate_data[col] = series + series[-1:] * (
                        series_length - len(series)
                    )
                else:
                    covariate_data[col] = [0.0] * series_length

            # Covariates span the whole schedule, which may run past the last target row.
            cov_df = pd.DataFrame(covariate_data, index=covariate_index)
            # Cast to float32 to match model dtype (notebook does this explicitly)
            cov_df = cov_df.astype("float32")
            logger.info(
                f"[Darts] Covariate DataFrame shape: {cov_df.shape}, columns: {list(cov_df.columns)}, dtype: float32"
            )

            # Validate covariate order matches model expectations
            if self._manifest and hasattr(self._manifest, "feature_columns"):
                actual_order = list(cov_df.columns)
                expected_order = self._manifest.feature_columns
                if actual_order != expected_order:
                    logger.error(f"[Darts] COVARIATE ORDER MISMATCH!")
                    logger.error(f"[Darts]   Expected: {expected_order}")
                    logger.error(f"[Darts]   Got:      {actual_order}")
                    logger.error(
                        f"[Darts]   This will likely cause inference to fail or produce incorrect results"
                    )
                else:
                    logger.info(f"[Darts] ✓ Covariate order validated successfully")

            # Create TimeSeries with same frequency as target
            covariates_series = TimeSeries.from_dataframe(cov_df)

            # CRITICAL: Scale covariates using Scaler(global_fit=True)
            # Pre-trained models expect scaled covariate inputs
            logger.info("[Darts] Scaling covariates with Scaler(global_fit=True)")
            covariate_scaler = Scaler(global_fit=True)

            # Fit scaler on training portion of covariates
            train_covariates = covariates_series[: ctx.train_rows]
            covariate_scaler.fit(train_covariates)

            # Transform the full covariate series
            future_covariates = covariate_scaler.transform(covariates_series)
            logger.info(
                f"[Darts] Scaled covariates: length={len(future_covariates)}, columns={len(cov_df.columns)}"
            )

        want_quantiles = bool(ctx.quantile_levels)
        # A deterministic Darts model (likelihood=None, e.g. this TiDE artifact)
        # raises if asked for num_samples > 1. Only sample when the model is
        # genuinely probabilistic; otherwise run a single path and synthesise
        # quantile bands from residuals downstream.
        model_is_probabilistic = self._supports_sampling()
        use_sampling = want_quantiles and model_is_probabilistic
        num_samples = 200 if use_sampling else 1
        blocks = list(ctx.blocks())
        # One forecast per block: issue windows share one length and a fixed
        # stride; the rolling schedule is back-to-back model_horizon_steps blocks.
        forecast_horizon = max(steps for _, steps in blocks)
        stride = blocks[1][0] - blocks[0][0] if len(blocks) > 1 else forecast_horizon

        logger.info(
            f"[Darts] Starting inference: {len(blocks)} forecast(s), {ctx.horizon} rows"
        )
        logger.info(
            f"[Darts] Model output_chunk_length: {ctx.model_horizon_steps} steps, "
            f"resolution: {ctx.resolution_minutes} min"
        )
        logger.info(
            f"[Darts] Covariates available: {list(ctx.covariates.keys()) if ctx.covariates else 'none'}"
        )
        logger.info(
            f"[Darts] Quantile mode: {want_quantiles}, probabilistic model: "
            f"{model_is_probabilistic}, samples: {num_samples}"
        )

        # Determine covariate argument name based on model type
        cov_kwarg_name = self._get_covariate_arg_name()
        logger.info(f"[Darts] Using covariate argument: {cov_kwarg_name}")

        if ctx.issued_covariates and future_covariates is not None:
            # Weather as issued: every origin gets its own covariate series (observed
            # before the origin, the forecast available at issue time from it on).
            # Overlapping windows need different values for the same hour, which a
            # single historical_forecasts covariate series cannot hold.
            input_rows = int(getattr(self._artifact, "input_chunk_length", 0) or 0)
            series_list = []
            covariate_list = []
            for origin, _steps in blocks:
                start = max(0, origin - input_rows) if input_rows else 0
                end = origin + forecast_horizon
                frame = cov_df.iloc[start:end].copy()
                window = ctx.window_covariates(origin)
                for col in expected_order:
                    issued = window.get(col)
                    if issued is None or col not in ctx.issued_covariates:
                        continue
                    frame[col] = [
                        issued[min(row, len(issued) - 1)] for row in range(start, end)
                    ]
                covariate_list.append(
                    covariate_scaler.transform(
                        TimeSeries.from_dataframe(frame.astype("float32"))
                    )
                )
                series_list.append(full_series_scaled[start:origin])
            logger.info(
                f"[Darts] Predicting {len(blocks)} forecast(s) with as-issued "
                f"covariates {sorted(ctx.issued_covariates)}"
            )
            forecasts_scaled = self._artifact.predict(
                n=forecast_horizon,
                series=series_list,
                num_samples=num_samples,
                verbose=False,
                **{cov_kwarg_name: covariate_list},
            )
        else:
            # historical_forecasts with retrain=False: every forecast only sees the
            # actuals before its own origin (notebook approach).
            first_origin = covariate_index[blocks[0][0]]
            logger.info(f"[Darts] Running historical_forecasts from {first_origin}")
            logger.info(
                f"[Darts] Forecast horizon: {forecast_horizon} steps, stride: {stride}"
            )
            hf_kwargs = {
                "series": full_series_scaled,  # train + validation actuals, scaled
                "start": first_origin,
                "forecast_horizon": forecast_horizon,
                "stride": stride,
                "last_points_only": False,
                "retrain": False,
                "verbose": False,
                "num_samples": num_samples,
                "overlap_end": True,
            }
            if future_covariates is not None:
                hf_kwargs[cov_kwarg_name] = future_covariates
                logger.info(f"[Darts] Passing covariates as '{cov_kwarg_name}'")
            forecasts_scaled = self._artifact.historical_forecasts(**hf_kwargs)
        if not isinstance(forecasts_scaled, list):
            forecasts_scaled = [forecasts_scaled]
        if not forecasts_scaled:
            source = (
                "predict"
                if ctx.issued_covariates and future_covariates is not None
                else "historical_forecasts"
            )
            raise ValueError(f"Darts {source} returned empty list")
        by_origin = {forecast.start_time(): forecast for forecast in forecasts_scaled}

        # Inverse transform each forecast back to the original scale, in block order.
        values: list[list[float]] = []
        for origin, steps in blocks:
            forecast = by_origin.get(covariate_index[origin])
            if forecast is None:
                raise ValueError(
                    f"historical_forecasts returned no forecast issued at {covariate_index[origin]}"
                )
            block_values = _prediction_values(
                target_scaler.inverse_transform(forecast)
            )[:steps]
            if len(block_values) < steps:
                logger.warning(
                    f"[Darts] Forecast from {covariate_index[origin]} has {len(block_values)} "
                    f"of {steps} steps - padding with its last value"
                )
                block_values.extend([block_values[-1]] * (steps - len(block_values)))
            values.extend(block_values)
        point = [round(float(_median(step_samples)), 4) for step_samples in values]
        # Only treat outputs as samples when we actually sampled. For a
        # deterministic model we pass an empty block so quantile bands are
        # synthesised from training residuals instead of a zero-width fan.
        sample_blocks = [values] if use_sampling else []
        logger.info(f"[Darts] Inference complete: {len(point)} points generated")

        quantiles = (
            self._quantiles_from_samples(ctx, point, sample_blocks)
            if want_quantiles
            else None
        )
        return ForecastResult(point=point, quantiles=quantiles)

    def _supports_sampling(self) -> bool:
        """Return True when the model can produce probabilistic samples.

        Darts deterministic models (``likelihood=None``) raise when called with
        ``num_samples > 1``. We check the model's own capability flag when
        present, falling back to the likelihood attribute.
        """
        # Darts exposes `_is_probabilistic` / `supports_probabilistic_prediction`
        # depending on version; check both, then the likelihood attribute.
        for attr in ("supports_probabilistic_prediction", "_is_probabilistic"):
            flag = getattr(self._artifact, attr, None)
            if isinstance(flag, bool):
                return flag
            if callable(flag):
                try:
                    return bool(flag())
                except Exception:  # noqa: BLE001 — capability probe must not crash
                    pass
        likelihood = getattr(self._artifact, "likelihood", None)
        return likelihood is not None

    def _get_covariate_arg_name(self) -> str:
        """Determine the correct covariate argument name for this model type.

        Returns:
            - 'past_covariates' for transformer, nbeats, random_forest, xgboost
            - 'future_covariates' for tide, lstm, gru, tft, tsmixer (default)
        """
        # Check model class name if available
        model_class = self._artifact.__class__.__name__.lower()

        # Models that use past_covariates
        if any(
            name in model_class
            for name in ["transformer", "nbeats", "randomforest", "xgb", "sklearn"]
        ):
            return "past_covariates"

        # Default to future_covariates for most neural models
        return "future_covariates"

    def _quantiles_from_samples(
        self,
        ctx: ForecastContext,
        point: list[float],
        sample_blocks: list[Any],
    ) -> dict[float, list[float]]:
        flat: list[list[float]] = []
        for block in sample_blocks:
            for step_samples in block:
                flat.append([float(value) for value in step_samples])
        # If the model returned a single deterministic path or identical sample fan,
        # synthesise bands from training residuals instead of degenerate zero-width intervals.
        if not flat or all(
            len(samples) <= 1 or (samples[-1] - samples[0] < 1e-9) for samples in flat
        ):
            return residual_quantile_bands(
                values=ctx.values,
                point=point,
                rows=ctx.output_rows(),
                train_rows=ctx.train_rows,
                rows_per_day=ctx.rows_per_day,
                quantile_levels=ctx.quantile_levels,
            )
        bands: dict[float, list[float]] = {level: [] for level in ctx.quantile_levels}
        for step_samples in flat:
            ordered = sorted(step_samples)
            for level in ctx.quantile_levels:
                bands[level].append(round(_quantile(ordered, level), 4))
        return bands

    def _fallback(
        self, ctx: ForecastContext, reason: str | None = None
    ) -> ForecastResult:
        baseline = SeasonalNaiveForecaster().predict(replace(ctx, params={}))
        return ForecastResult(
            point=baseline.point,
            quantiles=baseline.quantiles,
            fallback_triggered=True,
            fallback_reason=reason,
        )


def _as_2d(values: list[float]) -> Any:  # noqa: ANN401 — numpy array
    import numpy as np

    return np.asarray(values, dtype=float).reshape(-1, 1)


def _prediction_values(prediction: Any) -> list[list[float]]:  # noqa: ANN401
    """Normalise a Darts prediction to a (steps, samples) nested list."""
    import numpy as np

    array = np.asarray(prediction.all_values())  # (time, components, samples)
    array = array.reshape(array.shape[0], -1)  # collapse components × samples
    return [[float(value) for value in row] for row in array]


def _median(samples: list[float]) -> float:
    ordered = sorted(samples)
    return _quantile(ordered, 0.5)


def _quantile(sorted_values: list[float], level: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = level * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight
