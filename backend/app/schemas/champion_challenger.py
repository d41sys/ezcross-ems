"""Pydantic v2 schemas for Forecast Champion/Challenger policies and leaderboard."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ChampionMetric = Literal["smape", "mae", "rmse", "pinball", "crps", "r2"]
PromotionTrigger = Literal[
    "auto_evaluate",
    "manual_promote",
    "rollback",
    "scheduled_retrain",
]
LeaderboardRole = Literal["champion", "challenger"]


def _ensure_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be blank")
    return cleaned


class ChampionPolicyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    forecast_task_id: int
    primary_metric: ChampionMetric
    min_improvement_pct: float
    auto_promote_enabled: bool
    retrain_cron: str | None = None
    champion_experiment_id: int | None = None
    champion_algorithm: str | None = None
    champion_metric_value: float | None = None
    last_evaluated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ChampionPolicyUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    primary_metric: ChampionMetric | None = None
    min_improvement_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    auto_promote_enabled: bool | None = None
    retrain_cron: str | None = Field(default=None, max_length=64)


class CandidateMetricsRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    smape: float | None = None
    mae: float | None = None
    rmse: float | None = None
    r2: float | None = None
    pinball: float | None = None
    crps: float | None = None


class LeaderboardEntryRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    rank: int
    experiment_id: int
    experiment_name: str | None = None
    algorithm: str
    primary_metric: ChampionMetric
    primary_metric_value: float
    metrics: CandidateMetricsRead
    delta_vs_champion: float | None = None
    improvement_pct_vs_champion: float | None = None
    beats_threshold: bool = False
    role: LeaderboardRole
    completed_at: datetime | None = None


class PromotionEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    forecast_task_id: int
    trigger: PromotionTrigger
    previous_algorithm: str | None = None
    previous_experiment_id: int | None = None
    previous_metric_value: float | None = None
    new_algorithm: str
    new_experiment_id: int | None = None
    new_metric_value: float
    metric_name: ChampionMetric
    improvement_pct: float | None = None
    reason: str
    created_at: datetime


class TaskLeaderboardResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    forecast_task_id: int
    forecast_task_name: str
    forecast_type: str
    higher_is_better: bool
    policy: ChampionPolicyRead
    leaderboard: list[LeaderboardEntryRead]
    promotion_history: list[PromotionEventRead]


class EvaluateChallengersResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    promoted: bool
    reason: str
    promotion_event: PromotionEventRead | None = None
    leaderboard: TaskLeaderboardResponse


class ManualPromoteRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    experiment_id: int = Field(..., ge=1)
    algorithm: str = Field(..., min_length=1, max_length=80)
    reason: str = Field(
        default="Manual champion promotion",
        min_length=1,
        max_length=500,
    )
    trigger: Literal["manual_promote", "rollback"] = "manual_promote"

    @field_validator("algorithm", "reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        return _ensure_non_blank(value)
