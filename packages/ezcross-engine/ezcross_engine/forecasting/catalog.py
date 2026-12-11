"""Forecast model catalog: user-facing model specs, parameter validation and
availability probes.

This is the single source of truth for which forecasting models a product
surface may offer, which parameters each accepts (with bounds), and whether a
model can actually run in the current environment:

* Baselines fit on history at request time and only need their Python
  dependency (``statsmodels`` for ETS, ``lightgbm`` for quantile GBM).
* Pretrained models (TiDE/LSTM/GRU/XGBoost) additionally need a trusted
  registry artifact whose ``algorithm_id`` and ``target_role`` match.
* ``auto`` runs a validation-window tournament over every available candidate.
* ``innova_m1_tide`` is the Innova day-ahead pipeline (``innova_m1.py``): a fixed-window Korea TiDE checkpoint
  that brings its own gate-safe weather, so it needs no ``issued_covariates`` and runs on its own (never an
  ``auto`` candidate).
"""

from __future__ import annotations

import importlib
import importlib.util
import math
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ezcross_engine.forecasting.models import (
    ForecastModelManifest,
    ForecastModelRegistryError,
    list_forecast_models,
)
from ezcross_engine.registry import list_engines

if TYPE_CHECKING:
    from ezcross_engine.forecasting.innova_m1_data import InnovaM1Paths

AUTO_MODEL_ID = "auto"
DEFAULT_ENGINE_ID = "ezcross"

INNOVA_M1_MODEL_ID = "innova_m1_tide"
INNOVA_M1_FORECAST_TYPE = "electric_demand"
# Korea trained the checkpoints on 2024; the data grid (and so the delivery days) ends 2026-08-16.
INNOVA_M1_TRAINING_PERIOD = ("2024-01-01", "2024-12-31")
INNOVA_M1_TEST_PERIOD = ("2025-01-01", "2026-08-16")

ParamType = Literal["int", "float", "select"]


@dataclass(frozen=True)
class ParamSpec:
    """One tunable model parameter with its validation bounds."""

    key: str
    label: str
    type: ParamType
    default: float | int | str
    description: str
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: tuple[tuple[str, str], ...] | None = None


@dataclass(frozen=True)
class LookbackSpec:
    """Training-window bounds in days (``None`` default = all history)."""

    default_days: int | None
    min_days: int
    max_days: int
    editable: bool = True


@dataclass(frozen=True)
class GateSafeWeather:
    """A model that brings its own weather inputs, each one issued before the model's gate.

    A task using it selects no weather covariates and supplies no ``issued_covariates``; the model's protocol
    is the evidence that nothing published after the gate reaches a forecast (the engine fails the run
    otherwise). Observed weather columns selected as inputs are still refused by the milestone pre-flight.
    """

    milestone: str
    gate: str
    timezone: str
    description: str


@dataclass(frozen=True)
class ModelSpec:
    """Static description of a catalog model."""

    id: str
    name: str
    description: str
    supports_quantiles: bool
    params: tuple[ParamSpec, ...] = ()
    lookback: LookbackSpec | None = None
    runtime_modules: tuple[str, ...] = ()
    pretrained: bool = False
    # Models bound to one target: ``forecast_type`` is the only one they forecast.
    forecast_type: str | None = None
    training_period: tuple[str, str] | None = None
    resolution_minutes: int | None = None
    output_chunk_length: int | None = None
    gate_safe_weather: GateSafeWeather | None = None
    # Fixed window and inputs: runs on its own, never a candidate of the ``auto`` tournament.
    standalone: bool = False


_SEASON_OPTIONS = (("day", "Daily (24 h)"), ("week", "Weekly (7 days)"))

MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        id=AUTO_MODEL_ID,
        name="Auto (best on validation)",
        description=(
            "Evaluates every available candidate model on the validation window "
            "and keeps the one with the lowest primary metric."
        ),
        supports_quantiles=True,
    ),
    ModelSpec(
        id="seasonal_naive",
        name="Seasonal naive",
        description=(
            "Repeats the value observed one season earlier (same time yesterday "
            "or last week). Uncertainty bands come from empirical residuals."
        ),
        supports_quantiles=True,
        params=(
            ParamSpec(
                key="season",
                label="Season",
                type="select",
                default="day",
                options=_SEASON_OPTIONS,
                description="Which earlier period each forecast step repeats.",
            ),
        ),
    ),
    ModelSpec(
        id="ets",
        name="Holt-Winters (ETS)",
        description=(
            "Exponential smoothing with optional trend and seasonality, refit on "
            "the lookback window before every forecast block."
        ),
        supports_quantiles=True,
        params=(
            ParamSpec(
                key="trend",
                label="Trend",
                type="select",
                default="add_damped",
                options=(
                    ("none", "None"),
                    ("add", "Additive"),
                    ("add_damped", "Additive, damped"),
                ),
                description="Trend component of the smoothing model.",
            ),
            ParamSpec(
                key="seasonal",
                label="Seasonality",
                type="select",
                default="add",
                options=(
                    ("none", "None"),
                    ("add", "Additive"),
                    ("mul", "Multiplicative"),
                ),
                description=(
                    "Seasonal component. Multiplicative needs strictly positive "
                    "values and falls back to additive otherwise."
                ),
            ),
            ParamSpec(
                key="seasonal_period",
                label="Seasonal period",
                type="select",
                default="day",
                options=_SEASON_OPTIONS,
                description="Length of one seasonal cycle.",
            ),
        ),
        lookback=LookbackSpec(default_days=28, min_days=2, max_days=365),
        runtime_modules=("statsmodels.tsa.holtwinters",),
    ),
    ModelSpec(
        id="quantile_gbm",
        name="LightGBM quantile",
        description=(
            "Gradient-boosted trees on lag and calendar features, one regressor "
            "per quantile. Fit once on the training window."
        ),
        supports_quantiles=True,
        params=(
            ParamSpec(
                key="n_estimators",
                label="Trees",
                type="int",
                default=200,
                min=10,
                max=2000,
                step=10,
                description="Number of boosting rounds per quantile model.",
            ),
            ParamSpec(
                key="learning_rate",
                label="Learning rate",
                type="float",
                default=0.05,
                min=0.005,
                max=0.5,
                step=0.005,
                description="Shrinkage applied to each tree.",
            ),
            ParamSpec(
                key="num_leaves",
                label="Leaves per tree",
                type="int",
                default=31,
                min=4,
                max=255,
                step=1,
                description="Maximum leaves in one tree (model complexity).",
            ),
            ParamSpec(
                key="min_child_samples",
                label="Min samples per leaf",
                type="int",
                default=10,
                min=1,
                max=200,
                step=1,
                description="Minimum training rows in a leaf (regularisation).",
            ),
        ),
        lookback=LookbackSpec(default_days=90, min_days=3, max_days=730),
        runtime_modules=("lightgbm",),
    ),
    ModelSpec(
        id="tide",
        name="TiDE (pretrained)",
        description="Time-series Dense Encoder loaded from the trusted model registry.",
        supports_quantiles=True,
        # An installed artifact's trained window is the floor; up to a year of history may be read.
        lookback=LookbackSpec(default_days=7, min_days=1, max_days=365),
        runtime_modules=("darts", "torch", "pytorch_lightning"),
        pretrained=True,
    ),
    ModelSpec(
        id="lstm",
        name="LSTM (pretrained)",
        description="Recurrent neural network loaded from the trusted model registry.",
        supports_quantiles=True,
        runtime_modules=("darts", "torch", "pytorch_lightning"),
        pretrained=True,
    ),
    ModelSpec(
        id="gru",
        name="GRU (pretrained)",
        description="Gated recurrent network loaded from the trusted model registry.",
        supports_quantiles=True,
        runtime_modules=("darts", "torch", "pytorch_lightning"),
        pretrained=True,
    ),
    ModelSpec(
        id="xgboost",
        name="XGBoost (pretrained)",
        description="Gradient-boosted trees loaded from the trusted model registry.",
        supports_quantiles=True,
        runtime_modules=("darts", "xgboost"),
        pretrained=True,
    ),
    ModelSpec(
        id=INNOVA_M1_MODEL_ID,
        name="Innova M1 TiDE",
        description=(
            "Innova portfolio day-ahead: forecast issued 09:00 D-1 from all load up to 09:00 D-1, KNMI weather "
            "before the gate and ECMWF 18Z D-2 + ICON 48 h forecasts for day D; TiDE trained on 2024 "
            "(Korea checkpoint, no updates). Brings its own gate-safe weather; scored against Nominatie."
        ),
        supports_quantiles=False,
        params=(
            ParamSpec(
                key="lookback_hours",
                label="Lookback",
                type="select",
                default="96",
                options=(
                    ("48", "48 h"),
                    ("96", "96 h"),
                    ("168", "168 h"),
                    ("240", "240 h"),
                ),
                description="Hours of load history the checkpoint reads (fixed by the file).",
            ),
            ParamSpec(
                key="output_hours",
                label="Output length",
                type="select",
                default="40",
                options=(
                    ("40", "40 h from the gate"),
                    ("25", "25 h, day D only"),
                ),
                description="Window the checkpoint forecasts; the gate stays 09:00 D-1.",
            ),
            ParamSpec(
                key="weather_aggregation",
                label="Weather aggregation",
                type="select",
                default="weighted",
                options=(
                    ("weighted", "P4 load-weighted, 35 KNMI stations"),
                    ("mean", "35-station mean"),
                ),
                description="How the KNMI stations are combined (fixed by the file).",
            ),
            ParamSpec(
                key="seed",
                label="Seed",
                type="int",
                default=43,
                min=0,
                max=9999,
                step=1,
                description="Korea training seed; only installed checkpoints can run.",
            ),
        ),
        lookback=LookbackSpec(default_days=4, min_days=2, max_days=10, editable=False),
        runtime_modules=("darts", "torch", "pytorch_lightning", "pyarrow"),
        forecast_type=INNOVA_M1_FORECAST_TYPE,
        training_period=INNOVA_M1_TRAINING_PERIOD,
        resolution_minutes=60,
        output_chunk_length=40,
        gate_safe_weather=GateSafeWeather(
            milestone="M1",
            gate="09:00 Europe/Amsterdam on D-1",
            timezone="Europe/Amsterdam",
            description=(
                "KNMI measured weather before the gate; for day D the ECMWF IFS 18Z D-2 and ICON-Seamless "
                "previous_day2 forecasts, each issued before the gate (weather_source: mix, ec18 or d2icon)."
            ),
        ),
        standalone=True,
    ),
)

_SPECS_BY_ID: dict[str, ModelSpec] = {spec.id: spec for spec in MODEL_SPECS}

# Registry manifests may use the product forecast type or the short role name.
FORECAST_TYPE_ROLES: dict[str, tuple[str, ...]] = {
    "electric_demand": ("electric_demand", "load"),
    "pv_generation": ("pv_generation", "pv"),
    "market_price": ("market_price", "price"),
    "heat_demand": ("heat_demand", "heat"),
}

# Metrics where a higher value is better; everything else is an error score.
_HIGHER_IS_BETTER = frozenset({"r2"})


def get_model_spec(model_id: str) -> ModelSpec | None:
    """Return the catalog spec for ``model_id`` (``None`` when unknown)."""
    return _SPECS_BY_ID.get(model_id)


def catalog_model_ids() -> tuple[str, ...]:
    """All catalog model ids, ``auto`` first."""
    return tuple(spec.id for spec in MODEL_SPECS)


def metric_higher_is_better(metric: str) -> bool:
    """Whether a larger value of ``metric`` indicates a better forecast."""
    return metric in _HIGHER_IS_BETTER


def _clamp_number(spec: ParamSpec, raw: Any) -> float | int:  # noqa: ANN401
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        number = float(spec.default)
    if not math.isfinite(number):
        number = float(spec.default)
    if spec.min is not None:
        number = max(float(spec.min), number)
    if spec.max is not None:
        number = min(float(spec.max), number)
    return int(round(number)) if spec.type == "int" else number


def resolve_model_params(
    model_id: str,
    raw: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Validate ``raw`` params for ``model_id`` against its spec.

    Every declared key is present in the result: missing/invalid values take
    the default, numbers are clamped to ``[min, max]`` and unknown keys are
    dropped.
    """
    spec = _SPECS_BY_ID.get(model_id)
    if spec is None:
        return {}
    source = raw or {}
    resolved: dict[str, Any] = {}
    for param in spec.params:
        value = source.get(param.key, param.default)
        if param.type == "select":
            allowed = {option for option, _ in param.options or ()}
            resolved[param.key] = (
                value if isinstance(value, str) and value in allowed else param.default
            )
        else:
            resolved[param.key] = _clamp_number(param, value)
    return resolved


def resolve_lookback_days(model_id: str, raw: Any) -> int | None:  # noqa: ANN401
    """Clamp a requested lookback (days) for ``model_id``.

    ``None`` means "all history". Models without an editable lookback always
    resolve to ``None`` (the window is fixed by the model itself).
    """
    spec = _SPECS_BY_ID.get(model_id)
    if spec is None or spec.lookback is None or not spec.lookback.editable:
        return None
    if raw is None or raw == "":
        return None
    try:
        days = float(raw)
    except (TypeError, ValueError, OverflowError):
        return spec.lookback.default_days
    if not math.isfinite(days):
        return spec.lookback.default_days
    return max(spec.lookback.min_days, min(spec.lookback.max_days, int(round(days))))


def default_lookback_days(model_id: str) -> int | None:
    """Catalog default lookback for ``model_id`` (``None`` = all history)."""
    spec = _SPECS_BY_ID.get(model_id)
    if spec is None or spec.lookback is None or not spec.lookback.editable:
        return None
    return spec.lookback.default_days


# Dependencies probed by a real import. Native stacks that bundle their own
# OpenMP runtime (lightgbm, torch, xgboost) are only located: on macOS the
# LightGBM and PyTorch wheels each ship a libomp, and loading both into one
# process aborts it — the catalog must never be the one to load them.
_IMPORT_PROBED_MODULES = frozenset({"statsmodels.tsa.holtwinters"})


@lru_cache(maxsize=None)
def _module_available(module: str) -> bool:
    """Whether a runtime dependency is importable (see ``_IMPORT_PROBED_MODULES``)."""
    try:
        if module in _IMPORT_PROBED_MODULES:
            importlib.import_module(module)
            return True
        return importlib.util.find_spec(module) is not None
    except Exception:  # noqa: BLE001 — any import failure means unavailable
        return False


def _missing_runtime(spec: ModelSpec) -> list[str]:
    return [module for module in spec.runtime_modules if not _module_available(module)]


def _safe_manifests(model_dir: str | Path | None) -> list[ForecastModelManifest]:
    try:
        return list_forecast_models(model_dir)
    except ForecastModelRegistryError:
        return []


def find_pretrained_manifest(
    algorithm_id: str,
    forecast_type: str | None,
    *,
    model_dir: str | Path | None = None,
    manifests: list[ForecastModelManifest] | None = None,
) -> ForecastModelManifest | None:
    """Newest registry manifest matching ``algorithm_id`` and the target role."""
    roles = FORECAST_TYPE_ROLES.get(forecast_type or "", (forecast_type or "",))
    candidates = [
        manifest
        for manifest in (manifests if manifests is not None else _safe_manifests(model_dir))
        if manifest.algorithm_id == algorithm_id and manifest.target_role in roles
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda m: (m.model_version, m.created_at))


def manifest_lookback_days(manifest: ForecastModelManifest) -> int | None:
    """Input window (whole days) a trained artifact was built with, if known."""
    training = manifest.training_config
    steps = training.input_chunk_length if training else manifest.input_chunk_length
    minutes = (
        training.trained_resolution_minutes if training else manifest.resolution_minutes
    )
    if not steps or not minutes:
        return None
    return max(1, math.ceil(steps * minutes / (24 * 60)))


def manifest_required_covariates(manifest: ForecastModelManifest) -> list[str]:
    """Input columns a trained artifact cannot run without, in training order."""
    constraints = manifest.inference_constraints
    return list(constraints.required_covariates) if constraints else []


@dataclass(frozen=True)
class ModelAvailability:
    """Runtime availability of one catalog model."""

    available: bool
    reason: str | None = None
    manifest: ForecastModelManifest | None = None


def innova_m1_unavailable_reason(paths: InnovaM1Paths | None = None) -> str | None:
    """Why Innova M1 cannot run: its checkpoints or data are missing from the ioe-digires checkout."""
    from ezcross_engine.forecasting import innova_m1, innova_m1_data

    paths = paths if paths is not None else innova_m1_data.InnovaM1Paths.from_ioe_dir()
    hint = f"set {innova_m1_data.IOE_DIGIRES_ENV} to your ioe-digires checkout (now {paths.ioe_dir})"
    # Same pair rule as list_checkpoints (.pt + .pt.ckpt); orphans do not count.
    if not innova_m1.list_checkpoints(paths.checkpoints):
        return f"Innova M1 checkpoints not found in {paths.checkpoints}; {hint}"
    missing = innova_m1_data.missing_files(paths.data)
    if missing:
        return f"Innova M1 data not found in {paths.data} ({', '.join(missing)}); {hint}"
    return None


def model_availability(
    model_id: str,
    forecast_type: str | None,
    *,
    model_dir: str | Path | None = None,
    manifests: list[ForecastModelManifest] | None = None,
    innova_m1_paths: InnovaM1Paths | None = None,
) -> ModelAvailability:
    """Whether ``model_id`` can run for ``forecast_type`` right now."""
    spec = _SPECS_BY_ID.get(model_id)
    if spec is None:
        return ModelAvailability(False, f"Unknown model '{model_id}'")
    if spec.id == AUTO_MODEL_ID:
        return ModelAvailability(True)
    if spec.forecast_type is not None and forecast_type not in (None, spec.forecast_type):
        return ModelAvailability(False, f"{spec.name} forecasts {spec.forecast_type} only")
    if spec.id == INNOVA_M1_MODEL_ID:
        reason = innova_m1_unavailable_reason(innova_m1_paths)
        if reason:
            return ModelAvailability(False, reason)
    manifest: ForecastModelManifest | None = None
    if spec.pretrained:
        manifest = find_pretrained_manifest(
            model_id, forecast_type, model_dir=model_dir, manifests=manifests
        )
        if manifest is None:
            return ModelAvailability(
                False,
                f"No trained {spec.name.split(' (')[0]} model artifact installed "
                f"for {forecast_type or 'this target'}",
            )
    missing = _missing_runtime(spec)
    if missing:
        return ModelAvailability(
            False,
            "Runtime dependency not installed: " + ", ".join(sorted(missing)),
            manifest,
        )
    return ModelAvailability(True, None, manifest)


def auto_candidates(
    forecast_type: str | None,
    *,
    model_dir: str | Path | None = None,
    manifests: list[ForecastModelManifest] | None = None,
    innova_m1_paths: InnovaM1Paths | None = None,
) -> list[str]:
    """Available non-auto models the tournament evaluates, in catalog order."""
    manifests = manifests if manifests is not None else _safe_manifests(model_dir)
    return [
        spec.id
        for spec in MODEL_SPECS
        if spec.id != AUTO_MODEL_ID
        and not spec.standalone
        and model_availability(
            spec.id,
            forecast_type,
            model_dir=model_dir,
            manifests=manifests,
            innova_m1_paths=innova_m1_paths,
        ).available
    ]


def _param_payload(param: ParamSpec) -> dict[str, Any]:
    return {
        "key": param.key,
        "label": param.label,
        "type": param.type,
        "default": param.default,
        "min": param.min,
        "max": param.max,
        "step": param.step,
        "options": (
            [{"value": value, "label": label} for value, label in param.options]
            if param.options is not None
            else None
        ),
        "description": param.description,
    }


def _gate_safe_weather_payload(spec: ModelSpec) -> dict[str, Any] | None:
    gate = spec.gate_safe_weather
    if gate is None:
        return None
    payload: dict[str, Any] = {
        "milestone": gate.milestone,
        "gate": gate.gate,
        "timezone": gate.timezone,
        "description": gate.description,
    }
    if spec.id == INNOVA_M1_MODEL_ID:
        from ezcross_engine.forecasting import innova_m1

        payload["weather_sources"] = [
            {"value": source, "label": innova_m1.WEATHER_SOURCE_LABELS[source]}
            for source in innova_m1.WEATHER_SOURCES
        ]
        payload["default_weather_source"] = "mix"
    return payload


def _checkpoints_payload(
    spec: ModelSpec, paths: InnovaM1Paths | None
) -> list[dict[str, Any]] | None:
    if spec.id != INNOVA_M1_MODEL_ID:
        return None
    from ezcross_engine.forecasting import innova_m1, innova_m1_data

    paths = paths if paths is not None else innova_m1_data.InnovaM1Paths.from_ioe_dir()
    return [
        {
            "lookback_hours": choice.lookback_hours,
            "output_hours": choice.output_hours,
            "weather_aggregation": choice.weather_aggregation,
            "seed": choice.seed,
            "file": choice.filename,
        }
        for choice in innova_m1.list_checkpoints(paths.checkpoints)
    ]


def model_catalog(
    forecast_type: str | None,
    *,
    model_dir: str | Path | None = None,
    innova_m1_paths: InnovaM1Paths | None = None,
) -> dict[str, Any]:
    """Build the product-facing forecast model catalog for ``forecast_type``."""
    manifests = _safe_manifests(model_dir)
    models: list[dict[str, Any]] = []
    for spec in MODEL_SPECS:
        availability = model_availability(
            spec.id,
            forecast_type,
            model_dir=model_dir,
            manifests=manifests,
            innova_m1_paths=innova_m1_paths,
        )
        manifest = availability.manifest if spec.pretrained else None
        lookback: dict[str, Any] | None = None
        # An installed artifact needs at least the input window it was trained on;
        # a longer lookback is allowed where the spec makes it editable.
        fixed_days = manifest_lookback_days(manifest) if manifest is not None else None
        if fixed_days is not None:
            editable = spec.lookback is not None and spec.lookback.editable
            lookback = {
                "default_days": fixed_days,
                "min_days": fixed_days,
                "max_days": max(fixed_days, spec.lookback.max_days)
                if editable and spec.lookback
                else fixed_days,
                "editable": editable,
            }
        elif spec.lookback is not None:
            lookback = {
                "default_days": spec.lookback.default_days,
                "min_days": spec.lookback.min_days,
                "max_days": spec.lookback.max_days,
                "editable": spec.lookback.editable,
            }
        training = manifest.training_config if manifest is not None else None
        models.append(
            {
                "id": spec.id,
                "engine_id": DEFAULT_ENGINE_ID,
                "name": spec.name,
                "description": spec.description,
                "available": availability.available,
                "unavailable_reason": availability.reason,
                "supports_quantiles": spec.supports_quantiles,
                "lookback": lookback,
                "params": [_param_payload(param) for param in spec.params],
                # Dataset columns a pretrained artifact was trained on and needs.
                "required_covariates": (
                    manifest_required_covariates(manifest) if manifest else []
                ),
                # History the artifact was fitted on (inclusive), if recorded.
                "training_period": (
                    {
                        "start": training.trained_from.isoformat(),
                        "end": training.trained_to.isoformat(),
                    }
                    if training and training.trained_from and training.trained_to
                    else {"start": spec.training_period[0], "end": spec.training_period[1]}
                    if spec.training_period
                    else None
                ),
                # Step size and native output length of a pretrained artifact; the
                # engine does not resample, so callers must match the data to it.
                "resolution_minutes": (
                    (training.trained_resolution_minutes if training else None)
                    or manifest.resolution_minutes
                    if manifest
                    else spec.resolution_minutes
                ),
                "output_chunk_length": (
                    (training.output_chunk_length if training else None)
                    or manifest.output_chunk_length
                    if manifest
                    else spec.output_chunk_length
                ),
                # Set when the model brings its own weather issued before its gate (no issued_covariates).
                "gate_safe_weather": _gate_safe_weather_payload(spec),
                # Installed checkpoint combos of a checkpoint-backed model, else null.
                "checkpoints": _checkpoints_payload(spec, innova_m1_paths),
            }
        )
    return {
        "engines": [
            {"id": engine.id, "name": engine.name, "description": engine.description}
            for engine in list_engines()
            if engine.id == DEFAULT_ENGINE_ID
        ],
        "models": models,
        "auto": {
            "candidates": auto_candidates(
                forecast_type, manifests=manifests, innova_m1_paths=innova_m1_paths
            ),
        },
    }


__all__ = [
    "AUTO_MODEL_ID",
    "INNOVA_M1_FORECAST_TYPE",
    "INNOVA_M1_MODEL_ID",
    "INNOVA_M1_TEST_PERIOD",
    "INNOVA_M1_TRAINING_PERIOD",
    "DEFAULT_ENGINE_ID",
    "FORECAST_TYPE_ROLES",
    "MODEL_SPECS",
    "GateSafeWeather",
    "LookbackSpec",
    "ModelAvailability",
    "ModelSpec",
    "ParamSpec",
    "auto_candidates",
    "catalog_model_ids",
    "default_lookback_days",
    "find_pretrained_manifest",
    "innova_m1_unavailable_reason",
    "get_model_spec",
    "manifest_lookback_days",
    "manifest_required_covariates",
    "metric_higher_is_better",
    "model_availability",
    "resolve_lookback_days",
    "resolve_model_params",
]
