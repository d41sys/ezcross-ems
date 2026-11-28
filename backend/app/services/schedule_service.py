from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator


class RelativeTargetRule(BaseModel):
    """Run at a local wall-clock time for a relative target date.

    Example: forecast tomorrow before 09:00 today is represented as
    ``target_date_offset_days=1`` and ``execute_time="09:00"``.
    """

    target_date_offset_days: int = Field(ge=0, le=30)
    execute_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    timezone: str = Field(default="UTC", min_length=1, max_length=64)

    @field_validator("execute_time")
    @classmethod
    def validate_execute_time(cls, value: str) -> str:
        hour_text, minute_text = value.split(":", maxsplit=1)
        hour = int(hour_text)
        minute = int(minute_text)
        if hour > 23 or minute > 59:
            raise ValueError("execute_time must be a valid HH:MM value")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown timezone {value!r}") from exc
        return value


def _next_relative_target_run(
    now: datetime,
    rule: RelativeTargetRule,
) -> datetime:
    local_zone = ZoneInfo(rule.timezone)
    local_now = now.astimezone(local_zone)
    hour_text, minute_text = rule.execute_time.split(":", maxsplit=1)
    execution_time = time(hour=int(hour_text), minute=int(minute_text))
    local_execution = datetime.combine(
        local_now.date(),
        execution_time,
        tzinfo=local_zone,
    )
    if local_execution <= local_now:
        local_execution = local_execution + timedelta(days=1)
    return local_execution.astimezone(UTC)


def _parse_relative_target_rule(
    value: RelativeTargetRule | dict[str, Any] | None,
) -> RelativeTargetRule | None:
    if value is None:
        return None
    if isinstance(value, RelativeTargetRule):
        return value
    return RelativeTargetRule.model_validate(value)


def compute_next_schedule_run(
    *,
    now: datetime,
    interval_seconds: int | None,
    cron_expression: str | None,
    start_in_seconds: int | None = None,
    relative_target_rule: RelativeTargetRule | dict[str, Any] | None = None,
) -> datetime | None:
    """Compute a schedule fire time from interval, cron, or relative rule."""
    now_utc = now.astimezone(UTC)
    if start_in_seconds is not None:
        return now_utc + timedelta(seconds=start_in_seconds)
    if interval_seconds and interval_seconds > 0:
        return now_utc + timedelta(seconds=interval_seconds)
    if cron_expression:
        try:
            from croniter import croniter  # type: ignore[import-untyped]

            result = croniter(cron_expression, now_utc).get_next(datetime)
            return datetime(
                result.year,
                result.month,
                result.day,
                result.hour,
                result.minute,
                result.second,
                tzinfo=result.tzinfo or UTC,
            ).astimezone(UTC)
        except Exception:
            return None
    parsed_rule = _parse_relative_target_rule(relative_target_rule)
    if parsed_rule is not None:
        return _next_relative_target_run(now_utc, parsed_rule)
    return None
