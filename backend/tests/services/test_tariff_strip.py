from __future__ import annotations

from typing import Any

import pytest

from app.models.tariff_profile import TariffProfile
from app.services.tariff_service import _resolve_tariff_price_series

DAY = [float(hour) for hour in range(24)]


def _prices(
    strip: list[float], steps: int, dt_hours: float, **config: Any
) -> list[float]:
    tariff = TariffProfile(
        country="NL",
        tariff_type="dynamic_strip",
        feed_in_eur_per_kwh=0.07,
        config_json={"import_prices_eur_per_kwh": strip, **config},
    )
    bought, _ = _resolve_tariff_price_series(
        tariff, steps, dt_hours=dt_hours, month_indices=None
    )
    return bought


def test_the_price_of_an_hour_holds_for_its_four_quarters() -> None:
    assert _prices(DAY, 96, 0.25) == [hour for hour in DAY for _ in range(4)]


def test_the_times_of_a_strip_tell_how_long_a_price_holds() -> None:
    times = ["2026-01-01 00:00", "2026-01-01 00:30"]
    strip = [1.0, 2.0]
    assert _prices(strip, 4, 0.25, timestamps=times) == [1.0, 1.0, 2.0, 2.0]
    assert _prices(strip, 1, 1.0, timestamps=times) == [1.5]


@pytest.mark.parametrize("times", [None, ["t+0", "t+1"]])
def test_a_strip_that_does_not_tell_has_a_price_for_each_step(times: Any) -> None:
    assert _prices([1.0, 2.0, 3.0], 3, 0.25, timestamps=times) == [1.0, 2.0, 3.0]
