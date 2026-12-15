"""Service for Forecast Champion/Challenger policy, leaderboard, and promotions."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import ExperimentStatus
from app.models.experiment import Experiment
from app.models.forecast_champion import (
    ForecastChampionPolicy,
    ForecastPromotionEvent,
)
from app.models.forecast_task import ForecastTask
from app.schemas.champion_challenger import (
    CandidateMetricsRead,
    ChampionMetric,
    ChampionPolicyRead,
    ChampionPolicyUpdate,
    EvaluateChallengersResponse,
    LeaderboardEntryRead,
    PromotionEventRead,
    PromotionTrigger,
    TaskLeaderboardResponse,
)
from app.services.calculations.champion_ranking import (
    SUPPORTED_METRICS,
    compute_improvement_pct,
    is_higher_better,
    rank_forecast_candidates,
)
from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

_METRIC_ALIASES: dict[str, str] = {
    "smape": "smape",
    "mae": "mae",
    "rmse": "rmse",
    "r2": "r2",
    "r2_score": "r2",
    "r_squared": "r2",
    "pinball": "pinball",
    "pinball_loss": "pinball",
    "wql": "pinball",
    "crps": "crps",
}


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _extract_metrics_dict(raw: Any) -> dict[str, float]:
    """Extract canonical finite forecast metrics from a raw KPI mapping."""
    if not isinstance(raw, dict):
        return {}
    extracted: dict[str, float] = {}
    # First pass: canonical metric names take precedence over aliases (e.g. pinball over wql).
    for key, val in raw.items():
        if not isinstance(key, str):
            continue
        lower = key.strip().lower()
        if lower in SUPPORTED_METRICS:
            num = _finite_float(val)
            if num is not None:
                extracted[lower] = num
    # Second pass: fill remaining canonical metrics from known aliases.
    for key, val in raw.items():
        if not isinstance(key, str):
            continue
        canonical = _METRIC_ALIASES.get(key.strip().lower())
        if canonical and canonical not in extracted:
            num = _finite_float(val)
            if num is not None:
                extracted[canonical] = num
    return extracted


def _merge_metrics(*sources: Any) -> dict[str, float]:
    merged: dict[str, float] = {}
    for source in sources:
        for key, val in _extract_metrics_dict(source).items():
            if key not in merged:
                merged[key] = val
    return merged


def _validate_cron_expression(cron_expr: str) -> str:
    cleaned = cron_expr.strip()
    if not cleaned:
        return ""
    try:
        from croniter import croniter  # type: ignore[import-untyped]

        valid = bool(croniter.is_valid(cleaned))
    except ImportError:
        parts = cleaned.split()
        valid = len(parts) == 5
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid cron expression: '{cleaned}'",
        )
    return cleaned


async def _get_owned_task(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
) -> ForecastTask:
    result = await db.execute(
        select(ForecastTask).where(
            ForecastTask.id == task_id,
            ForecastTask.owner_id == user_id,
        )
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Forecast task not found",
        )
    return task


async def _get_or_create_policy(
    db: AsyncSession,
    *,
    task: ForecastTask,
    user_id: int,
) -> ForecastChampionPolicy:
    result = await db.execute(
        select(ForecastChampionPolicy).where(
            ForecastChampionPolicy.forecast_task_id == task.id,
        )
    )
    policy = result.scalar_one_or_none()
    if policy is not None:
        return policy

    policy = ForecastChampionPolicy(
        forecast_task_id=task.id,
        user_id=user_id,
        primary_metric="smape",
        min_improvement_pct=2.0,
        auto_promote_enabled=True,
        retrain_cron=None,
    )
    db.add(policy)
    try:
        await db.commit()
        await db.refresh(policy)
    except IntegrityError:
        await db.rollback()
        retry = await db.execute(
            select(ForecastChampionPolicy).where(
                ForecastChampionPolicy.forecast_task_id == task.id,
            )
        )
        existing = retry.scalar_one_or_none()
        if existing is None:
            raise
        return existing
    return policy


def _extract_candidates_from_experiments(
    experiments: list[Experiment],
) -> list[dict[str, Any]]:
    """Extract real completed model candidates and stored KPIs from Experiments."""
    candidates_by_key: dict[tuple[int, str], dict[str, Any]] = {}

    for exp in experiments:
        if exp.status != ExperimentStatus.COMPLETED:
            continue
        results = exp.results if isinstance(exp.results, dict) else {}
        if not results:
            continue

        completed_at = exp.completed_at or exp.created_at
        extracted_for_exp = False

        # 1. Auto-selection tournament candidates (ezcross_engine workflow output)
        selection_report = results.get("model_selection_report")
        if isinstance(selection_report, dict) and isinstance(
            selection_report.get("candidates"), list
        ):
            for entry in selection_report["candidates"]:
                if not isinstance(entry, dict):
                    continue
                if entry.get("status") not in (None, "completed"):
                    continue
                algo = str(
                    entry.get("ran_model_id") or entry.get("model_id") or ""
                ).strip()
                if not algo:
                    continue
                metrics = _merge_metrics(entry.get("metrics"), entry.get("scores"))
                if not metrics:
                    continue
                key = (exp.id, algo)
                if key not in candidates_by_key or len(metrics) > len(
                    candidates_by_key[key]["metrics"]
                ):
                    candidates_by_key[key] = {
                        "experiment_id": exp.id,
                        "experiment_name": exp.name,
                        "algorithm": algo,
                        "metrics": metrics,
                        "completed_at": completed_at,
                    }
                    extracted_for_exp = True

        # 2. Explicit per-model KPI dictionaries (`models`, `per_model_metrics`, `algorithms`)
        for container_key in ("models", "per_model_metrics", "algorithms"):
            container = results.get(container_key)
            if not isinstance(container, dict):
                continue
            for algo_key, raw_entry in container.items():
                if not isinstance(algo_key, str) or not algo_key.strip():
                    continue
                if isinstance(raw_entry, dict):
                    metrics = _merge_metrics(
                        raw_entry.get("metrics"),
                        raw_entry.get("scores"),
                        raw_entry.get("kpis"),
                        raw_entry,
                    )
                else:
                    metrics = {}
                if not metrics:
                    continue
                algo = algo_key.strip()
                key = (exp.id, algo)
                if key not in candidates_by_key or len(metrics) > len(
                    candidates_by_key[key]["metrics"]
                ):
                    candidates_by_key[key] = {
                        "experiment_id": exp.id,
                        "experiment_name": exp.name,
                        "algorithm": algo,
                        "metrics": metrics,
                        "completed_at": completed_at,
                    }
                    extracted_for_exp = True

        # 3. Single-model run results (`effective_config.scores`, `metrics`, `kpis`, or flat keys)
        effective = results.get("effective_config")
        effective_dict = effective if isinstance(effective, dict) else {}
        run_config = (
            exp.forecast_run_config if isinstance(exp.forecast_run_config, dict) else {}
        )
        single_metrics = _merge_metrics(
            effective_dict.get("scores"),
            results.get("metrics"),
            results.get("kpis"),
            results,
        )
        if single_metrics:
            algo = str(
                effective_dict.get("chosen_model_id")
                or effective_dict.get("candidate_model_id")
                or effective_dict.get("requested_model_id")
                or run_config.get("requested_model_id")
                or (exp.algorithm_ids[0] if exp.algorithm_ids else "")
                or exp.engine_id
            ).strip()
            if algo:
                key = (exp.id, algo)
                if not extracted_for_exp or key not in candidates_by_key:
                    candidates_by_key[key] = {
                        "experiment_id": exp.id,
                        "experiment_name": exp.name,
                        "algorithm": algo,
                        "metrics": single_metrics,
                        "completed_at": completed_at,
                    }
                elif len(single_metrics) > len(candidates_by_key[key]["metrics"]):
                    candidates_by_key[key]["metrics"] = {
                        **candidates_by_key[key]["metrics"],
                        **single_metrics,
                    }

    return list(candidates_by_key.values())


async def _load_completed_candidates(
    db: AsyncSession,
    *,
    task_id: int,
    user_id: int,
) -> list[dict[str, Any]]:
    result = await db.execute(
        select(Experiment)
        .where(
            Experiment.forecast_task_id == task_id,
            Experiment.created_by == user_id,
            Experiment.status == ExperimentStatus.COMPLETED,
        )
        .order_by(Experiment.completed_at.desc(), Experiment.id.desc())
    )
    experiments = list(result.scalars().all())
    return _extract_candidates_from_experiments(experiments)


async def _load_promotion_history(
    db: AsyncSession,
    *,
    task_id: int,
    user_id: int,
    limit: int = 50,
) -> list[ForecastPromotionEvent]:
    result = await db.execute(
        select(ForecastPromotionEvent)
        .where(
            ForecastPromotionEvent.forecast_task_id == task_id,
            ForecastPromotionEvent.user_id == user_id,
        )
        .order_by(
            ForecastPromotionEvent.created_at.desc(),
            ForecastPromotionEvent.id.desc(),
        )
        .limit(limit)
    )
    return list(result.scalars().all())


def _build_current_champion_dict(
    policy: ForecastChampionPolicy,
) -> dict[str, Any] | None:
    if policy.champion_algorithm is None or policy.champion_metric_value is None:
        return None
    return {
        "experiment_id": policy.champion_experiment_id,
        "algorithm": policy.champion_algorithm,
        "metric_value": policy.champion_metric_value,
    }


def _to_leaderboard_response(
    *,
    task: ForecastTask,
    policy: ForecastChampionPolicy,
    ranking: dict[str, Any],
    events: list[ForecastPromotionEvent],
) -> TaskLeaderboardResponse:
    entries = [
        LeaderboardEntryRead(
            rank=int(row["rank"]),
            experiment_id=int(row["experiment_id"]),
            experiment_name=row.get("experiment_name"),
            algorithm=str(row["algorithm"]),
            primary_metric=cast(ChampionMetric, row["primary_metric"]),
            primary_metric_value=float(row["primary_metric_value"]),
            metrics=CandidateMetricsRead.model_validate(row["metrics"]),
            delta_vs_champion=row["delta_vs_champion"],
            improvement_pct_vs_champion=row["improvement_pct_vs_champion"],
            beats_threshold=bool(row["beats_threshold"]),
            role=cast(Literal["champion", "challenger"], row["role"]),
            completed_at=row.get("completed_at"),
        )
        for row in ranking["ranked"]
    ]
    return TaskLeaderboardResponse(
        forecast_task_id=task.id,
        forecast_task_name=task.name,
        forecast_type=task.forecast_type,
        higher_is_better=bool(ranking["higher_is_better"]),
        policy=ChampionPolicyRead.model_validate(policy),
        leaderboard=entries,
        promotion_history=[PromotionEventRead.model_validate(ev) for ev in events],
    )


async def _emit_promotion_notification(
    db: AsyncSession,
    *,
    task: ForecastTask,
    user_id: int,
    event: ForecastPromotionEvent,
) -> None:
    try:
        title = f"Champion promoted: {event.new_algorithm}"
        await NotificationService.create(
            db,
            user_id=user_id,
            workspace_id=task.workspace_id,
            notification_type="forecast.champion_promoted",
            title=title[:200],
            body=event.reason,
            metadata={
                "forecast_task_id": task.id,
                "experiment_id": event.new_experiment_id,
                "algorithm": event.new_algorithm,
                "metric_name": event.metric_name,
                "trigger": event.trigger,
                "href": f"/dashboard/forecasting-leaderboard?taskId={task.id}",
            },
        )
    except Exception:
        logger.warning(
            "Failed to create champion promotion notification for task %d",
            task.id,
            exc_info=True,
        )


async def get_task_leaderboard(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
) -> TaskLeaderboardResponse:
    """Return champion policy, ranked model leaderboard, and promotion audit history."""
    task = await _get_owned_task(db, user_id=user_id, task_id=task_id)
    policy = await _get_or_create_policy(db, task=task, user_id=user_id)
    candidates = await _load_completed_candidates(db, task_id=task.id, user_id=user_id)
    ranking = rank_forecast_candidates(
        {
            "candidates": candidates,
            "primary_metric": policy.primary_metric,
            "current_champion": _build_current_champion_dict(policy),
            "min_improvement_pct": policy.min_improvement_pct,
        }
    )
    events = await _load_promotion_history(db, task_id=task.id, user_id=user_id)
    return _to_leaderboard_response(
        task=task,
        policy=policy,
        ranking=ranking,
        events=events,
    )


async def update_policy(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
    payload: ChampionPolicyUpdate,
) -> ChampionPolicyRead:
    """Update champion/challenger evaluation policy for a ForecastTask."""
    task = await _get_owned_task(db, user_id=user_id, task_id=task_id)
    policy = await _get_or_create_policy(db, task=task, user_id=user_id)

    fields_set = payload.model_fields_set
    metric_changed = False

    if "primary_metric" in fields_set and payload.primary_metric is not None:
        if payload.primary_metric not in SUPPORTED_METRICS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported primary metric: {payload.primary_metric}",
            )
        if payload.primary_metric != policy.primary_metric:
            policy.primary_metric = payload.primary_metric
            metric_changed = True

    if "min_improvement_pct" in fields_set and payload.min_improvement_pct is not None:
        if payload.min_improvement_pct < 0.0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="min_improvement_pct must be >= 0",
            )
        policy.min_improvement_pct = float(payload.min_improvement_pct)

    if (
        "auto_promote_enabled" in fields_set
        and payload.auto_promote_enabled is not None
    ):
        policy.auto_promote_enabled = bool(payload.auto_promote_enabled)

    if "retrain_cron" in fields_set:
        if payload.retrain_cron is None or not payload.retrain_cron.strip():
            policy.retrain_cron = None
        else:
            policy.retrain_cron = _validate_cron_expression(payload.retrain_cron)

    # Re-align champion_metric_value if the primary metric changed so subsequent
    # evaluations never compare numbers from different metric scales.
    if metric_changed and policy.champion_algorithm is not None:
        candidates = await _load_completed_candidates(
            db, task_id=task.id, user_id=user_id
        )
        matched = next(
            (
                cand
                for cand in candidates
                if cand["algorithm"] == policy.champion_algorithm
                and (
                    policy.champion_experiment_id is None
                    or cand["experiment_id"] == policy.champion_experiment_id
                )
            ),
            None,
        )
        new_val = (
            _finite_float(matched["metrics"].get(policy.primary_metric))
            if matched is not None
            else None
        )
        policy.champion_metric_value = new_val

    await db.commit()
    await db.refresh(policy)
    return ChampionPolicyRead.model_validate(policy)


async def evaluate_challengers(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
    trigger: PromotionTrigger = "auto_evaluate",
) -> EvaluateChallengersResponse:
    """Rank completed runs and promote the winning challenger if policy allows."""
    task = await _get_owned_task(db, user_id=user_id, task_id=task_id)
    policy = await _get_or_create_policy(db, task=task, user_id=user_id)
    candidates = await _load_completed_candidates(db, task_id=task.id, user_id=user_id)

    ranking = rank_forecast_candidates(
        {
            "candidates": candidates,
            "primary_metric": policy.primary_metric,
            "current_champion": _build_current_champion_dict(policy),
            "min_improvement_pct": policy.min_improvement_pct,
        }
    )

    now = datetime.now(UTC)
    policy.last_evaluated_at = now
    promoted = False
    event: ForecastPromotionEvent | None = None
    reason = str(ranking["reason"])

    should_promote = bool(ranking["should_promote"]) and ranking["winner"] is not None
    if should_promote and not policy.auto_promote_enabled:
        reason = (
            f"{reason} Auto-promotion is disabled by policy; manual promotion required."
        )
        await db.commit()
        await db.refresh(policy)
    elif should_promote and ranking["winner"] is not None:
        winner = ranking["winner"]
        event = ForecastPromotionEvent(
            forecast_task_id=task.id,
            user_id=user_id,
            trigger=trigger,
            previous_algorithm=policy.champion_algorithm,
            previous_experiment_id=policy.champion_experiment_id,
            previous_metric_value=policy.champion_metric_value,
            new_algorithm=str(winner["algorithm"]),
            new_experiment_id=int(winner["experiment_id"]),
            new_metric_value=float(winner["primary_metric_value"]),
            metric_name=policy.primary_metric,
            improvement_pct=winner["improvement_pct_vs_champion"],
            reason=reason[:500],
        )
        policy.champion_experiment_id = int(winner["experiment_id"])
        policy.champion_algorithm = str(winner["algorithm"])
        policy.champion_metric_value = float(winner["primary_metric_value"])
        db.add(event)
        await db.commit()
        await db.refresh(policy)
        await db.refresh(event)
        promoted = True
        await _emit_promotion_notification(db, task=task, user_id=user_id, event=event)
    else:
        await db.commit()
        await db.refresh(policy)

    # Recompute leaderboard snapshot with updated champion markers.
    refreshed_ranking = rank_forecast_candidates(
        {
            "candidates": candidates,
            "primary_metric": policy.primary_metric,
            "current_champion": _build_current_champion_dict(policy),
            "min_improvement_pct": policy.min_improvement_pct,
        }
    )
    events = await _load_promotion_history(db, task_id=task.id, user_id=user_id)
    leaderboard = _to_leaderboard_response(
        task=task,
        policy=policy,
        ranking=refreshed_ranking,
        events=events,
    )
    return EvaluateChallengersResponse(
        promoted=promoted,
        reason=reason,
        promotion_event=(
            PromotionEventRead.model_validate(event) if event is not None else None
        ),
        leaderboard=leaderboard,
    )


async def manual_promote(
    db: AsyncSession,
    *,
    user_id: int,
    task_id: int,
    experiment_id: int,
    algorithm: str,
    reason: str = "Manual champion promotion",
    trigger: Literal["manual_promote", "rollback"] = "manual_promote",
) -> EvaluateChallengersResponse:
    """Manually promote (or roll back to) a verified completed run/algorithm on a task."""
    task = await _get_owned_task(db, user_id=user_id, task_id=task_id)
    policy = await _get_or_create_policy(db, task=task, user_id=user_id)
    candidates = await _load_completed_candidates(db, task_id=task.id, user_id=user_id)

    cleaned_algo = algorithm.strip()
    target = next(
        (
            cand
            for cand in candidates
            if cand["experiment_id"] == experiment_id
            and cand["algorithm"] == cleaned_algo
        ),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Completed candidate run for experiment {experiment_id} "
                f"and algorithm '{cleaned_algo}' not found on this task"
            ),
        )

    metric_value = _finite_float(target["metrics"].get(policy.primary_metric))
    if metric_value is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Candidate '{cleaned_algo}' (experiment {experiment_id}) does not "
                f"report primary metric '{policy.primary_metric}'"
            ),
        )

    improvement_pct: float | None = None
    if policy.champion_metric_value is not None:
        improvement_pct = round(
            compute_improvement_pct(
                metric_value,
                policy.champion_metric_value,
                higher_is_better=is_higher_better(policy.primary_metric),
            ),
            4,
        )

    cleaned_reason = reason.strip()[:500] or "Manual champion promotion"
    now = datetime.now(UTC)

    event = ForecastPromotionEvent(
        forecast_task_id=task.id,
        user_id=user_id,
        trigger=trigger,
        previous_algorithm=policy.champion_algorithm,
        previous_experiment_id=policy.champion_experiment_id,
        previous_metric_value=policy.champion_metric_value,
        new_algorithm=cleaned_algo,
        new_experiment_id=experiment_id,
        new_metric_value=metric_value,
        metric_name=policy.primary_metric,
        improvement_pct=improvement_pct,
        reason=cleaned_reason,
    )
    policy.champion_experiment_id = experiment_id
    policy.champion_algorithm = cleaned_algo
    policy.champion_metric_value = metric_value
    policy.last_evaluated_at = now
    db.add(event)
    await db.commit()
    await db.refresh(policy)
    await db.refresh(event)

    await _emit_promotion_notification(db, task=task, user_id=user_id, event=event)

    refreshed_ranking = rank_forecast_candidates(
        {
            "candidates": candidates,
            "primary_metric": policy.primary_metric,
            "current_champion": _build_current_champion_dict(policy),
            "min_improvement_pct": policy.min_improvement_pct,
        }
    )
    events = await _load_promotion_history(db, task_id=task.id, user_id=user_id)
    leaderboard = _to_leaderboard_response(
        task=task,
        policy=policy,
        ranking=refreshed_ranking,
        events=events,
    )
    return EvaluateChallengersResponse(
        promoted=True,
        reason=cleaned_reason,
        promotion_event=PromotionEventRead.model_validate(event),
        leaderboard=leaderboard,
    )
