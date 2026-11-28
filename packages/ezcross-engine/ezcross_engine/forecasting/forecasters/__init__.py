"""Forecaster tiers and the dispatch factory.

Two tiers conform to the :class:`Forecaster` protocol:

* Baseline (always importable): ``seasonal_naive``; plus ``ets`` (needs
  ``[statsmodels]``) and ``quantile_gbm`` (needs ``[lgbm]``) which import
  their heavy dependency lazily inside ``predict``. ``arima`` is a legacy
  alias that runs ETS; it is not offered by the model catalog.
* Registry artifacts: a model unpickled from the trusted registry is wrapped
  in :class:`ArtifactForecaster` for real inference.

``build_forecaster`` picks the tier:
- a usable registry artifact → :class:`ArtifactForecaster`;
- a known baseline id → that baseline;
- anything else (e.g. ``tide``/``lstm`` with no model) → seasonal-naive.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ezcross_engine.forecasting.forecasters.base import (
    ForecastContext,
    Forecaster,
    ForecastResult,
)
from ezcross_engine.forecasting.forecasters.darts_adapter import (
    ArtifactForecaster,
    is_predictable,
)
from ezcross_engine.forecasting.forecasters.seasonal_naive import (
    SeasonalNaiveForecaster,
)

if TYPE_CHECKING:
    from ezcross_engine.forecasting.models import LoadedForecastModel


def _build_ets() -> Forecaster:
    from ezcross_engine.forecasting.forecasters.statistical import (
        ExponentialSmoothingForecaster,
    )

    return ExponentialSmoothingForecaster()


def _build_quantile_gbm() -> Forecaster:
    from ezcross_engine.forecasting.forecasters.quantile_gbm import (
        QuantileGBMForecaster,
    )

    return QuantileGBMForecaster()


# Explicit baseline algorithm ids. Unknown ids fall back to seasonal-naive.
BASELINE_REGISTRY: dict[str, Callable[[], Forecaster]] = {
    "seasonal_naive": SeasonalNaiveForecaster,
    "ets": _build_ets,
    "arima": _build_ets,
    "quantile_gbm": _build_quantile_gbm,
}


def build_forecaster(
    algorithm_id: str,
    *,
    loaded_model: LoadedForecastModel | None = None,
    want_quantiles: bool = False,
) -> Forecaster:
    """Resolve the forecaster for an algorithm id and optional model artifact."""
    if loaded_model is not None and is_predictable(loaded_model.artifact):
        return ArtifactForecaster(
            loaded_model.artifact,
            algorithm_id=algorithm_id,
            manifest=loaded_model.manifest,
        )
    factory = BASELINE_REGISTRY.get(algorithm_id)
    if factory is not None:
        return factory()
    return SeasonalNaiveForecaster()


__all__ = [
    "ArtifactForecaster",
    "BASELINE_REGISTRY",
    "ForecastContext",
    "ForecastResult",
    "Forecaster",
    "SeasonalNaiveForecaster",
    "build_forecaster",
    "is_predictable",
]
