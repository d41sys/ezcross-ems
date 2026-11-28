from datetime import UTC, datetime

import pytest

from app.services.schedule_service import (
    RelativeTargetRule,
    compute_next_schedule_run,
)


def test_relative_target_rule_runs_today_when_before_local_cutoff() -> None:
    now = datetime(2026, 7, 7, 6, 30, tzinfo=UTC)  # 08:30 in Amsterdam

    next_run = compute_next_schedule_run(
        now=now,
        interval_seconds=None,
        cron_expression=None,
        start_in_seconds=None,
        relative_target_rule=RelativeTargetRule(
            target_date_offset_days=1,
            execute_time="09:00",
            timezone="Europe/Amsterdam",
        ),
    )

    assert next_run == datetime(2026, 7, 7, 7, 0, tzinfo=UTC)


def test_relative_target_rule_rolls_to_tomorrow_after_local_cutoff() -> None:
    now = datetime(2026, 7, 7, 7, 30, tzinfo=UTC)  # 09:30 in Amsterdam

    next_run = compute_next_schedule_run(
        now=now,
        interval_seconds=None,
        cron_expression=None,
        start_in_seconds=None,
        relative_target_rule=RelativeTargetRule(
            target_date_offset_days=1,
            execute_time="09:00",
            timezone="Europe/Amsterdam",
        ),
    )

    assert next_run == datetime(2026, 7, 8, 7, 0, tzinfo=UTC)


def test_relative_target_rule_rejects_invalid_time() -> None:
    with pytest.raises(ValueError, match="execute_time"):
        RelativeTargetRule(
            target_date_offset_days=1,
            execute_time="25:00",
            timezone="Europe/Amsterdam",
        )
