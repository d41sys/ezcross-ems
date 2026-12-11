"""Celery task: compute SHAP explanations asynchronously.

Phase 1: Production-ready SHAP computation with Redis caching.
Critical for performance when SHAP takes 5-10s on complex scenarios.

Import path:  app.tasks.shap_task
Task name:    shap.compute_explanation
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from collections.abc import Callable
from decimal import Decimal
from numbers import Real
from pathlib import Path
from typing import Any, Concatenate, Protocol, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import SimulationStatus
from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)
from app.tasks.async_bridge import run_async_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

_SUPPORTED_ALGORITHMS: frozenset[str] = frozenset({"sac", "ppo"})
_MAX_HORIZON_HOURS = 8760

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:\s/]*:)[^@\s/]+@"),
        r"\1[REDACTED]@",
    ),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
)


class _AsyncResult(Protocol):
    id: str | None


class _BoundTask(Protocol):
    def update_state(
        self,
        *,
        state: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None: ...


class _CeleryTask[**P, R](Protocol):
    name: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...

    def delay(self, *args: P.args, **kwargs: P.kwargs) -> _AsyncResult: ...

    def apply_async(
        self,
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        **options: Any,
    ) -> _AsyncResult: ...


def _celery_bound_task[**P, R](
    *,
    name: str,
    max_retries: int,
) -> Callable[[Callable[Concatenate[_BoundTask, P], R]], _CeleryTask[P, R]]:
    def _decorator(
        func: Callable[Concatenate[_BoundTask, P], R],
    ) -> _CeleryTask[P, R]:
        return cast(
            _CeleryTask[P, R],
            celery_app.task(bind=True, name=name, max_retries=max_retries)(func),
        )

    return _decorator


def _sanitize_error(exc: BaseException, *, max_len: int = 300) -> str:
    """Return a single-line, credential-redacted error summary."""
    raw = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = type(exc).__name__
    for pattern, replacement in _SECRET_PATTERNS:
        raw = pattern.sub(replacement, raw)
    return raw[:max_len]


def _safe_update_state(
    task: _BoundTask,
    *,
    state: str,
    meta: dict[str, Any],
) -> None:
    try:
        task.update_state(state=state, meta=meta)
    except Exception as exc:
        logger.debug(
            "SHAP task state update skipped (state=%s): %s",
            state,
            _sanitize_error(exc),
        )


async def _safe_rollback(db: AsyncSession) -> None:
    try:
        await db.rollback()
    except Exception as rollback_exc:
        logger.warning(
            "SHAP task DB rollback failed: %s",
            _sanitize_error(rollback_exc),
        )


def _has_non_finite_value(value: Any) -> bool:
    if isinstance(value, (bool, int)):
        return False
    if isinstance(value, (float, Decimal)):
        return not math.isfinite(float(value))
    if isinstance(value, Real):
        return not math.isfinite(float(value))
    if isinstance(value, dict):
        return any(
            _has_non_finite_value(k) or _has_non_finite_value(v)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_has_non_finite_value(item) for item in value)
    return False


def _coerce_finite_float(
    value: object,
    *,
    field_name: str,
    non_negative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, Real)):
        raise ValueError(f"Invalid {field_name}: expected a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Invalid {field_name}: non-finite numeric value")
    if non_negative and numeric < 0.0:
        raise ValueError(f"Invalid {field_name}: must be non-negative")
    return numeric


def _extract_finite_series(
    forecast_data: dict[str, Any],
    keys: tuple[str, ...],
    *,
    default_value: float,
    horizon: int,
    non_negative: bool = False,
) -> list[float]:
    raw: object = None
    matched_key = keys[0]
    for key in keys:
        if key in forecast_data and forecast_data[key] is not None:
            raw = forecast_data[key]
            matched_key = key
            break

    if raw is None:
        return [default_value] * horizon

    if not isinstance(raw, list):
        raise ValueError(f"Invalid {matched_key}: expected a list of numbers")
    if len(raw) < horizon:
        raise ValueError(
            f"Invalid {matched_key}: length {len(raw)} is shorter than horizon {horizon}"
        )

    return [
        _coerce_finite_float(
            item,
            field_name=f"{matched_key}[{idx}]",
            non_negative=non_negative,
        )
        for idx, item in enumerate(raw[:horizon])
    ]


def _validate_task_inputs(
    simulation_id: object,
    algorithm: object,
    force_recompute: object,
) -> tuple[int, str, bool]:
    if (
        not isinstance(simulation_id, int)
        or isinstance(simulation_id, bool)
        or simulation_id <= 0
    ):
        raise ValueError("Invalid simulation_id: expected a positive integer")
    if not isinstance(algorithm, str) or not algorithm.strip():
        raise ValueError("Invalid algorithm: expected a non-empty string")
    algorithm_norm = algorithm.strip().lower()
    if algorithm_norm not in _SUPPORTED_ALGORITHMS:
        raise ValueError(f"Algorithm {algorithm} does not support SHAP")
    if not isinstance(force_recompute, bool):
        raise ValueError("Invalid force_recompute: expected a boolean")
    return simulation_id, algorithm_norm, force_recompute


def _build_problem_inputs(
    *,
    strategy_id: int | None,
    horizon_hours: object,
    forecast_data_raw: object,
    pv_factor: object,
) -> ProblemInputs:
    if horizon_hours is None:
        horizon = 24
    elif (
        isinstance(horizon_hours, int)
        and not isinstance(horizon_hours, bool)
        and 1 <= horizon_hours <= _MAX_HORIZON_HOURS
    ):
        horizon = horizon_hours
    else:
        raise ValueError(
            f"Invalid simulation horizon_hours: expected integer in 1..{_MAX_HORIZON_HOURS}"
        )

    if forecast_data_raw is None:
        forecast_data: dict[str, Any] = {}
    elif isinstance(forecast_data_raw, dict):
        forecast_data = forecast_data_raw
    else:
        raise ValueError("Invalid simulation forecast_data: expected a mapping")

    # Keys as persisted by simulation_runner: tariffs.{import,export}_prices,
    # demand, and pv before pv_factor is applied.
    tariffs_raw = forecast_data.get("tariffs")
    if tariffs_raw is None:
        tariffs: dict[str, Any] = {}
    elif isinstance(tariffs_raw, dict):
        tariffs = tariffs_raw
    else:
        raise ValueError("Invalid forecast_data.tariffs: expected a mapping")
    import_prices = _extract_finite_series(
        tariffs,
        ("import_prices",),
        default_value=0.25,
        horizon=horizon,
        non_negative=False,
    )
    export_prices = _extract_finite_series(
        tariffs,
        ("export_prices",),
        default_value=0.10,
        horizon=horizon,
        non_negative=False,
    )
    demand_forecast = _extract_finite_series(
        forecast_data,
        ("demand",),
        default_value=3.0,
        horizon=horizon,
        non_negative=True,
    )
    pv_scale = _coerce_finite_float(
        pv_factor, field_name="pv_factor", non_negative=True
    )
    pv_forecast_p50 = [
        value * pv_scale
        for value in _extract_finite_series(
            forecast_data,
            ("pv",),
            default_value=0.0,
            horizon=horizon,
            non_negative=True,
        )
    ]

    asset_specs_raw = forecast_data.get("assets", [])
    if asset_specs_raw is None:
        asset_specs_raw = []
    if not isinstance(asset_specs_raw, list):
        raise ValueError("Invalid forecast_data.assets: expected a list")

    asset_specs: list[AssetSpec] = []
    for idx, asset_data in enumerate(asset_specs_raw):
        if not isinstance(asset_data, dict):
            raise ValueError(f"Invalid forecast_data.assets[{idx}]: expected a mapping")
        if _has_non_finite_value(asset_data):
            raise ValueError(
                f"Invalid forecast_data.assets[{idx}]: contains non-finite values"
            )
        capacity_kwh_raw = asset_data.get("capacity_kwh")
        capacity_kwh = (
            None
            if capacity_kwh_raw is None
            else _coerce_finite_float(
                capacity_kwh_raw,
                field_name=f"assets[{idx}].capacity_kwh",
                non_negative=True,
            )
        )
        asset_specs.append(
            AssetSpec(
                asset_id=asset_data.get("asset_id", 0),
                asset_type=asset_data.get("asset_type", "BATTERY"),
                capacity_kw=_coerce_finite_float(
                    asset_data.get("capacity_kw", 5.0),
                    field_name=f"assets[{idx}].capacity_kw",
                    non_negative=True,
                ),
                capacity_kwh=capacity_kwh,
                soc_min=_coerce_finite_float(
                    asset_data.get("soc_min", 0.1),
                    field_name=f"assets[{idx}].soc_min",
                    non_negative=True,
                ),
                soc_max=_coerce_finite_float(
                    asset_data.get("soc_max", 0.9),
                    field_name=f"assets[{idx}].soc_max",
                    non_negative=True,
                ),
                charge_efficiency=_coerce_finite_float(
                    asset_data.get("charge_efficiency", 0.95),
                    field_name=f"assets[{idx}].charge_efficiency",
                    non_negative=True,
                ),
                discharge_efficiency=_coerce_finite_float(
                    asset_data.get("discharge_efficiency", 0.95),
                    field_name=f"assets[{idx}].discharge_efficiency",
                    non_negative=True,
                ),
            )
        )

    return ProblemInputs(
        environment_id=strategy_id or 1,
        horizon_hours=horizon,
        pv_forecast_p50=pv_forecast_p50,
        demand_forecast=demand_forecast,
        assets=asset_specs,
        tariffs=TariffSchedule(
            import_prices=import_prices,
            export_prices=export_prices,
        ),
    )


def _build_solution(
    *,
    algorithm: str,
    dispatch_raw: object,
    kpis_raw: object,
    solve_time_raw: object,
) -> Solution:
    if not isinstance(dispatch_raw, list) or not dispatch_raw:
        raise ValueError("Simulation dispatch is missing or empty")

    dispatch_objs: list[HourlyDispatch] = []
    for idx, hour_data in enumerate(dispatch_raw):
        if not isinstance(hour_data, dict):
            raise ValueError(f"Invalid dispatch[{idx}]: expected a mapping")
        hour_val = hour_data.get("hour", idx)
        if not isinstance(hour_val, int) or isinstance(hour_val, bool) or hour_val < 0:
            raise ValueError(
                f"Invalid dispatch[{idx}].hour: expected a non-negative integer"
            )
        dispatch_objs.append(
            HourlyDispatch(
                hour=hour_val,
                pv_kw=_coerce_finite_float(
                    hour_data.get("pv_kw", 0.0),
                    field_name=f"dispatch[{idx}].pv_kw",
                    non_negative=True,
                ),
                battery_charge_kw=_coerce_finite_float(
                    hour_data.get("battery_charge_kw", 0.0),
                    field_name=f"dispatch[{idx}].battery_charge_kw",
                    non_negative=True,
                ),
                battery_discharge_kw=_coerce_finite_float(
                    hour_data.get("battery_discharge_kw", 0.0),
                    field_name=f"dispatch[{idx}].battery_discharge_kw",
                    non_negative=True,
                ),
                grid_import_kw=_coerce_finite_float(
                    hour_data.get("grid_import_kw", 0.0),
                    field_name=f"dispatch[{idx}].grid_import_kw",
                    non_negative=True,
                ),
                grid_export_kw=_coerce_finite_float(
                    hour_data.get("grid_export_kw", 0.0),
                    field_name=f"dispatch[{idx}].grid_export_kw",
                    non_negative=True,
                ),
                battery_soc=_coerce_finite_float(
                    hour_data.get("battery_soc", 0.0),
                    field_name=f"dispatch[{idx}].battery_soc",
                    non_negative=True,
                ),
            )
        )

    if kpis_raw is None:
        kpis_dict: dict[str, Any] = {}
    elif isinstance(kpis_raw, dict):
        kpis_dict = kpis_raw
    else:
        raise ValueError("Invalid simulation kpis: expected a mapping")

    kpis_obj = KPIs(
        total_cost_eur=_coerce_finite_float(
            kpis_dict.get("total_cost_eur", 0.0),
            field_name="kpis.total_cost_eur",
            non_negative=False,
        ),
        grid_import_kwh=_coerce_finite_float(
            kpis_dict.get("grid_import_kwh", 0.0),
            field_name="kpis.grid_import_kwh",
            non_negative=True,
        ),
        grid_export_kwh=_coerce_finite_float(
            kpis_dict.get("grid_export_kwh", 0.0),
            field_name="kpis.grid_export_kwh",
            non_negative=True,
        ),
        self_consumption_pct=_coerce_finite_float(
            kpis_dict.get("self_consumption_pct", 0.0),
            field_name="kpis.self_consumption_pct",
            non_negative=True,
        ),
        self_sufficiency_pct=_coerce_finite_float(
            kpis_dict.get("self_sufficiency_pct", 0.0),
            field_name="kpis.self_sufficiency_pct",
            non_negative=True,
        ),
        peak_import_kw=_coerce_finite_float(
            kpis_dict.get("peak_import_kw", 0.0),
            field_name="kpis.peak_import_kw",
            non_negative=True,
        ),
    )

    solve_time_s = (
        0.0
        if solve_time_raw is None
        else _coerce_finite_float(
            solve_time_raw,
            field_name="solve_time_s",
            non_negative=True,
        )
    )

    return Solution(
        algorithm=algorithm,
        status="optimal",
        dispatch=dispatch_objs,
        kpis=kpis_obj,
        solve_time_s=solve_time_s,
    )


def _load_rl_model(algorithm: str, model_path: Path) -> Any:
    """Load the trained RL policy model for SHAP computation."""
    if not model_path.is_file():
        raise ValueError(f"Model not found: {model_path}")

    from stable_baselines3 import PPO, SAC

    model: Any = (
        PPO.load(str(model_path)) if algorithm == "ppo" else SAC.load(str(model_path))
    )

    logger.info("Loaded %s model from %s", algorithm.upper(), model_path)
    return model


@_celery_bound_task(name="shap.compute_explanation", max_retries=1)
def compute_shap_task(
    self: _BoundTask,
    simulation_id: int,
    algorithm: str,
    force_recompute: bool = False,
) -> dict[str, Any]:
    """Celery task: compute SHAP feature importance for a completed simulation.

    Workflow:
    1. Fetch simulation results and input state from database
    2. Load trained RL model (SAC/PPO)
    3. Compute SHAP values using KernelExplainer
    4. Aggregate feature importance across hours
    5. Store results in shap_explanations table with cache key (state_hash)
    6. Set expires_at for Redis-style TTL (24h default)

    Args:
        simulation_id: ID of completed simulation
        algorithm: Algorithm name (e.g., "sac", "ppo")
        force_recompute: Force recomputation even if cached

    Returns:
        {"status": "COMPLETED", "simulation_id": 42, "explanation_id": 123, ...}
        {"status": "CACHED", "simulation_id": 42, "explanation_id": 123}
        {"status": "FAILED", "simulation_id": 42, "algorithm": "sac", "error": "..."}
    """
    try:
        sim_id, algorithm_norm, force_flag = _validate_task_inputs(
            simulation_id,
            algorithm,
            force_recompute,
        )
    except ValueError as exc:
        sanitized = _sanitize_error(exc)
        logger.warning(
            "SHAP task rejected invalid inputs: simulation_id=%r algorithm=%r error=%s",
            simulation_id,
            algorithm,
            sanitized,
        )
        _safe_update_state(
            self,
            state="FAILURE",
            meta={
                "simulation_id": simulation_id,
                "algorithm": algorithm,
                "error": sanitized,
            },
        )
        return {
            "status": "FAILED",
            "simulation_id": simulation_id,
            "algorithm": algorithm,
            "error": sanitized,
        }

    async def _compute() -> dict[str, Any]:
        """Inner async function to compute SHAP explanation."""
        from sqlalchemy import select

        from app.core.database import AsyncSessionLocal
        from app.models.simulation import Simulation
        from app.repositories.explanation_repository import (
            create_shap_explanation,
            get_shap_by_state_hash,
        )
        from app.services.cache_service import CacheService
        from app.services.shap_explainer import ShapExplainerService

        async with AsyncSessionLocal() as db:
            try:
                sim_result = await db.execute(
                    select(Simulation).where(Simulation.id == sim_id)
                )
                sim = sim_result.scalar_one_or_none()

                if sim is None:
                    raise ValueError(f"Simulation {sim_id} not found")

                status_value = (
                    sim.status.value
                    if isinstance(sim.status, SimulationStatus)
                    else str(sim.status)
                )
                if status_value != SimulationStatus.COMPLETED.value:
                    raise ValueError(
                        f"Simulation {sim_id} not completed (status: {status_value})"
                    )

                if sim.kpis is not None and not isinstance(sim.kpis, dict):
                    raise ValueError("Invalid simulation kpis: expected a mapping")

                # Compute state hash for caching (reject non-finite KPI values)
                state_dict = {
                    "simulation_id": sim_id,
                    "algorithm": algorithm_norm,
                    "kpis": sim.kpis,
                }
                try:
                    state_str = json.dumps(
                        state_dict,
                        sort_keys=True,
                        allow_nan=False,
                    )
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        "Invalid simulation kpis: must be finite JSON-serializable values"
                    ) from exc
                state_hash = hashlib.sha256(state_str.encode()).hexdigest()[:16]

                # Check cache (unless force recompute)
                if not force_flag:
                    cached = await get_shap_by_state_hash(
                        db,
                        state_hash,
                        algorithm_norm,
                    )
                    if cached is not None:
                        logger.info(
                            "SHAP explanation cache hit: simulation_id=%d state_hash=%s",
                            sim_id,
                            state_hash,
                        )
                        return {
                            "status": "CACHED",
                            "simulation_id": sim_id,
                            "explanation_id": cached.id,
                        }

                # Validate inputs & solution payloads before loading RL model
                inputs = _build_problem_inputs(
                    strategy_id=sim.strategy_id,
                    horizon_hours=sim.horizon_hours,
                    forecast_data_raw=sim.forecast_data,
                    pv_factor=sim.pv_factor,
                )
                solution = _build_solution(
                    algorithm=algorithm_norm,
                    dispatch_raw=sim.dispatch,
                    kpis_raw=sim.kpis,
                    solve_time_raw=sim.solve_time_s,
                )

                model_path = Path("models") / algorithm_norm / "latest.zip"
                model = _load_rl_model(algorithm_norm, model_path)

                cache_service = CacheService()
                shap_service = ShapExplainerService(cache_service)

                t0 = time.perf_counter()
                explanations = await shap_service.explain_solution(
                    model=model,
                    inputs=inputs,
                    solution=solution,
                    hours=list(range(min(24, len(solution.dispatch)))),
                )
                computation_time = time.perf_counter() - t0
                if not math.isfinite(computation_time) or computation_time < 0.0:
                    raise ValueError("Invalid non-finite SHAP computation duration")

                aggregated = shap_service.aggregate_temporal(
                    explanations, period="daily"
                )
                if not isinstance(aggregated, dict) or _has_non_finite_value(
                    aggregated
                ):
                    raise ValueError(
                        "Aggregated SHAP feature importance is malformed or non-finite"
                    )

                top_features_list = shap_service.get_top_features(explanations, top_k=5)
                top_features = [str(feat) for feat, _ in top_features_list]

                explanation = await create_shap_explanation(
                    db=db,
                    simulation_id=sim_id,
                    algorithm=algorithm_norm,
                    state_hash=state_hash,
                    feature_importance=aggregated,
                    top_features=top_features,
                    computation_time_s=computation_time,
                    shap_method="KernelExplainer",
                    ttl_hours=24,
                )

                logger.info(
                    "SHAP computed: sim_id=%d time=%.2fs top_features=%s",
                    sim_id,
                    computation_time,
                    top_features,
                )

                return {
                    "status": "COMPLETED",
                    "simulation_id": sim_id,
                    "explanation_id": explanation.id,
                    "computation_time_s": computation_time,
                    "top_features": top_features,
                }
            except Exception:
                await _safe_rollback(db)
                raise

    try:
        _safe_update_state(
            self,
            state="PROGRESS",
            meta={
                "simulation_id": sim_id,
                "algorithm": algorithm_norm,
                "status": "Starting SHAP computation...",
            },
        )
        _safe_update_state(
            self,
            state="PROGRESS",
            meta={
                "percent": 30,
                "step": "computing_shap",
                "simulation_id": sim_id,
            },
        )

        result = run_async_task(_compute)

        _safe_update_state(
            self,
            state="PROGRESS",
            meta={
                "percent": 90,
                "step": "storing_results",
                "simulation_id": sim_id,
            },
        )

        logger.info(
            "SHAP task completed: simulation_id=%d status=%s",
            sim_id,
            result["status"],
        )

        return result

    except Exception as exc:
        sanitized = _sanitize_error(exc)
        logger.error(
            "SHAP task failed: simulation_id=%d algorithm=%s error=%s",
            sim_id,
            algorithm_norm,
            sanitized,
        )
        _safe_update_state(
            self,
            state="FAILURE",
            meta={
                "simulation_id": sim_id,
                "algorithm": algorithm_norm,
                "error": sanitized,
            },
        )
        return {
            "status": "FAILED",
            "simulation_id": sim_id,
            "algorithm": algorithm_norm,
            "error": sanitized,
        }
