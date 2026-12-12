"""Pydantic v2 schemas for Alert Rules (P1) and Dataset Data Quality (P18)."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.notification import NotificationOut

AlertRuleType = Literal[
    "forecast_degradation",
    "forecast_drift",
    "grid_limit_breach",
    "run_failed",
    "data_quality_low",
]

AlertOperator = Literal["gt", "gte", "lt", "lte"]
DataQualityGrade = Literal["excellent", "good", "fair", "poor"]
DataQualitySeverity = Literal["info", "warning", "critical"]


def _require_non_blank(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Value must not be blank")
    return cleaned


def _require_finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("Value must be finite")
    return float(value)


class AlertRuleCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1, max_length=120)
    rule_type: AlertRuleType
    metric: str = Field(min_length=1, max_length=64)
    operator: AlertOperator
    threshold: float
    cooldown_minutes: int = Field(default=60, ge=0, le=10080)
    is_enabled: bool = True
    workspace_id: int | None = Field(default=None, ge=1)
    environment_id: int | None = Field(default=None, ge=1)

    @field_validator("name", "metric")
    @classmethod
    def validate_non_blank(cls, v: str) -> str:
        return _require_non_blank(v)

    @field_validator("threshold")
    @classmethod
    def validate_threshold(cls, v: float) -> float:
        return _require_finite(v)


class AlertRuleUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str | None = Field(default=None, min_length=1, max_length=120)
    rule_type: AlertRuleType | None = None
    metric: str | None = Field(default=None, min_length=1, max_length=64)
    operator: AlertOperator | None = None
    threshold: float | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=10080)
    is_enabled: bool | None = None
    workspace_id: int | None = Field(default=None, ge=1)
    environment_id: int | None = Field(default=None, ge=1)

    @field_validator("name", "metric")
    @classmethod
    def validate_non_blank(cls, v: str | None) -> str | None:
        return _require_non_blank(v) if v is not None else None

    @field_validator("threshold")
    @classmethod
    def validate_threshold(cls, v: float | None) -> float | None:
        return _require_finite(v) if v is not None else None


class AlertRuleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    user_id: int
    workspace_id: int | None
    environment_id: int | None
    name: str
    rule_type: AlertRuleType
    metric: str
    operator: AlertOperator
    threshold: float
    cooldown_minutes: int
    is_enabled: bool
    last_triggered_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AlertEvaluateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    rule_type: AlertRuleType
    metric: str = Field(min_length=1, max_length=64)
    value: float
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = None
    workspace_id: int | None = Field(default=None, ge=1)
    environment_id: int | None = Field(default=None, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    auto_notify_if_no_rule: bool = False

    @field_validator("metric")
    @classmethod
    def validate_metric(cls, v: str) -> str:
        return _require_non_blank(v)

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str | None) -> str | None:
        return _require_non_blank(v) if v is not None else None

    @field_validator("value")
    @classmethod
    def validate_value(cls, v: float) -> float:
        return _require_finite(v)


class AlertEvaluateResult(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    triggered_rule_ids: list[int]
    skipped_cooldown_rule_ids: list[int]
    notifications_created: int
    notification_ids: list[int]


class AlertSummaryRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    total_rules: int = Field(ge=0)
    enabled_rules: int = Field(ge=0)
    unread_alerts_count: int = Field(ge=0)
    recent_triggered: list[NotificationOut]


class DataQualityIssueRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    code: str
    severity: DataQualitySeverity
    count: int = Field(ge=0)
    message: str
    column: str | None = None


class ColumnQualityRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    column: str
    total_points: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    missing_pct: float = Field(ge=0.0, le=100.0)
    gap_count: int = Field(ge=0)
    spike_count: int = Field(ge=0)
    stuck_run_count: int = Field(ge=0)
    stuck_points: int = Field(ge=0)
    out_of_bounds_count: int = Field(ge=0)
    quality_score: float = Field(ge=0.0, le=100.0)
    grade: DataQualityGrade
    issues: list[DataQualityIssueRead]


class DatasetQualityCheckRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    values: list[float | None] | None = None
    timestamps: list[str] | None = None
    expected_interval_minutes: float | None = Field(default=None, gt=0.0)
    min_bound: float | None = None
    max_bound: float | None = None
    stuck_run_threshold: int = Field(default=6, ge=2, le=1000)
    spike_z_threshold: float = Field(default=4.5, gt=0.0, le=50.0)
    notify: bool = True


class DatasetQualityRead(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    dataset_id: int
    dataset_name: str
    checked_at: datetime
    overall_score: float = Field(ge=0.0, le=100.0)
    grade: DataQualityGrade
    total_rows: int = Field(ge=0)
    columns_checked: int = Field(ge=0)
    missing_pct: float = Field(ge=0.0, le=100.0)
    gap_count: int = Field(ge=0)
    spike_count: int = Field(ge=0)
    stuck_run_count: int = Field(ge=0)
    stuck_points: int = Field(ge=0)
    out_of_bounds_count: int = Field(ge=0)
    columns: list[ColumnQualityRead]
    issues: list[DataQualityIssueRead]
    notifications_created: int = Field(default=0, ge=0)
