from datetime import UTC, datetime
from typing import Any

import pytest

from app.models.experiment_schedule import ExperimentSchedule
from app.services.schedule_service import (
    RelativeTargetRule,
    compute_next_schedule_run,
    next_usual_run,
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


def test_a_cron_expression_and_whole_days_keep_their_time_of_day_in_the_zone() -> None:
    def cron(now: datetime, zone: str | None) -> datetime | None:
        return compute_next_schedule_run(
            now=now,
            interval_seconds=None,
            cron_expression="0 6 * * *",
            timezone=zone,
        )

    july = datetime(2026, 7, 1, tzinfo=UTC)
    assert cron(july, "Europe/Amsterdam") == datetime(2026, 7, 1, 4, tzinfo=UTC)
    assert cron(july, None) == datetime(2026, 7, 1, 6, tzinfo=UTC)

    # The clock goes forward in the night of 28 to 29 March.
    eight_o_clock = datetime(2026, 3, 28, 7, tzinfo=UTC)
    assert cron(eight_o_clock, "Europe/Amsterdam") == datetime(
        2026, 3, 29, 4, tzinfo=UTC
    )
    daily = ExperimentSchedule(
        name="Daily",
        interval_seconds=86400,
        timezone="Europe/Amsterdam",
        next_run_at=eight_o_clock,
    )
    assert next_usual_run(daily, eight_o_clock) == datetime(2026, 3, 29, 6, tzinfo=UTC)
    daily.timezone = None
    assert next_usual_run(daily, eight_o_clock) == datetime(2026, 3, 29, 7, tzinfo=UTC)

    # 02:30 does not exist on 29 March: that run is at 03:30, the next one at 02:30.
    night = ExperimentSchedule(
        name="Night",
        interval_seconds=86400,
        timezone="Europe/Amsterdam",
        next_run_at=datetime(2026, 3, 28, 1, 30, tzinfo=UTC),
        template_config={"time_of_day": "02:30:00"},
    )
    night.next_run_at = next_usual_run(night, night.next_run_at)
    assert night.next_run_at == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    assert next_usual_run(night, night.next_run_at) == datetime(
        2026, 3, 30, 0, 30, tzinfo=UTC
    )


def test_relative_target_rule_rejects_invalid_time() -> None:
    with pytest.raises(ValueError, match="execute_time"):
        RelativeTargetRule(
            target_date_offset_days=1,
            execute_time="25:00",
            timezone="Europe/Amsterdam",
        )


@pytest.mark.parametrize(
    ("timing", "planned", "expected"),
    [
        # Daily at 06:00, paused for a week, resumed at 15:00.
        ({"cron_expression": "0 6 * * *"}, (7, 6), (15, 6)),
        ({"interval_seconds": 86400}, (7, 6), (15, 6)),
        ({"interval_seconds": 3600 * 6}, (7, 6), (14, 18)),
        (
            {
                "template_config": {
                    "relative_target_rule": {
                        "target_date_offset_days": 1,
                        "execute_time": "08:00",
                        "timezone": "Europe/Amsterdam",
                    }
                }
            },
            (7, 6),
            (15, 6),
        ),
        # Its time has not come yet.
        ({"interval_seconds": 86400}, (15, 9), (15, 9)),
        # It runs every time from now on, also when that is now.
        ({"interval_seconds": 86400}, (14, 15), (15, 15)),
        ({"cron_expression": "0 6 * * *"}, None, (15, 6)),
        # Once: that time is past.
        ({}, (7, 6), None),
    ],
)
def test_a_resumed_schedule_waits_for_its_next_usual_time(
    timing: dict[str, Any],
    planned: tuple[int, int] | None,
    expected: tuple[int, int] | None,
) -> None:
    def moment(at: tuple[int, int] | None) -> datetime | None:
        return datetime(2026, 7, *at, tzinfo=UTC) if at else None

    schedule = ExperimentSchedule(name="Daily", next_run_at=moment(planned), **timing)
    now = datetime(2026, 7, 14, 15, tzinfo=UTC)
    assert next_usual_run(schedule, now) == moment(expected)
