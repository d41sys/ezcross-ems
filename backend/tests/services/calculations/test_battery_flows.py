"""Splitting a run's battery power by direction, on the hours a run stores."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from app.models.environment_run import EnvironmentRun
from app.services.calculations.battery_flows import split_battery_flows
from app.services.environment_endpoint_service import build_run_battery_flows
from app.services.environment_run_runner import _solve_single_row, _solve_single_row_ai

_FLOWS = ("pv_to_battery", "grid_to_battery", "battery_to_demand", "battery_to_grid")
_POWER = (
    "pv",
    "demand",
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
)


def _hours(*hours: tuple[float, ...], **extra: list[float]) -> dict[str, list[float]]:
    """Stored series from (pv, demand, import, export, charge, discharge) per hour."""
    series = {name: [hour[i] for hour in hours] for i, name in enumerate(_POWER)}
    kwh = 50.0 + np.cumsum(
        np.subtract(series["battery_charge"], series["battery_discharge"])
    )
    return {**series, "soc": kwh.tolist(), **extra}


def _split(series: dict[str, list[float]]) -> dict[str, Any]:
    return split_battery_flows(
        series,
        capacity_kwh=100.0,
        charge_efficiency=1.0,
        discharge_efficiency=1.0,
        soc_unit="kwh",
    )


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        ((5, 2, 1, 0, 4, 0), (3, 1, 0, 0)),  # surplus PV first, the rest from the grid
        ((0, 2, 0, 1, 0, 3), (0, 0, 2, 1)),  # demand first, the rest to the grid
        ((0, 0, 4, 0, 4, 0), (0, 4, 0, 0)),  # night
        ((5, 2, 0, 1, 2, 0), (2, 0, 0, 0)),  # PV to spare after the battery
        ((3.33, 3.33, 0, 0, 0.01, 0), (0.01, 0, 0, 0)),  # rounding is never import
        ((0, 0, 0, 0, 0, 0), (0, 0, 0, 0)),
    ],
)
def test_splits_one_hour(hour: tuple[float, ...], expected: tuple[float, ...]) -> None:
    result = _split(_hours(hour))
    assert result["reason"] is None
    assert tuple(result["flows"][name][0] for name in _FLOWS) == expected


def test_uses_the_pv_that_is_left_after_curtailment() -> None:
    # 5 kW of PV with 2 kW curtailed: 1 kW of surplus, so 3 of the 4 kW are imported.
    hour = (5.0, 2.0, 3.0, 0.0, 4.0, 0.0)
    assert _split(_hours(hour))["reason"] == "power_balance"
    flows = _split(_hours(hour, pv_curtailed=[2.0]))["flows"]
    assert (flows["pv_to_battery"], flows["grid_to_battery"]) == ([1.0], [3.0])


@pytest.mark.parametrize(
    ("series", "reason", "failed_hours"),
    [
        # Import cut at the contracted power.
        (_hours((0, 5, 5, 0, 0, 0), (0, 5, 3, 0, 0, 0)), "power_balance", 1),
        # The battery is full again after midnight without having charged.
        (
            _hours((0, 2, 2, 0, 0, 0), (0, 2, 2, 0, 0, 0), soc=[10, 50]),
            "battery_energy",
            1,
        ),
        (_hours((0, 0, 0, 0, 3, 3)), "both_directions", 1),
        (_hours((0, 1, 1, 0, 0, 0), soc=[50, 50]), "incomplete", 0),
        (_hours((0, 1, 1, 0, 0, 0), pv=[None]), "incomplete", 0),  # type: ignore[list-item]
        ({"demand": [1.0]}, "incomplete", 0),
        ({}, "incomplete", 0),
    ],
)
def test_says_why_a_run_is_not_split(
    series: dict[str, list[float]], reason: str, failed_hours: int
) -> None:
    assert _split(series) == {
        "flows": None,
        "reason": reason,
        "failed_hours": failed_hours,
    }


def _solved_run(ai: bool, **settings: str) -> tuple[EnvironmentRun, dict[str, Any]]:
    rng = np.random.default_rng(7)
    hour = np.arange(8760) % 24
    demand = 6.0 + 4.0 * rng.random(8760)
    pv = np.clip(np.sin((hour - 6) / 12 * np.pi), 0, None) * 25.0 * rng.random(8760)
    row = {
        "id": "1",
        "pvFactor": "1.5",
        "batteryCapacity": "80",
        "batteryRate": "20",
        "socMin": "10",
        "powerContract": "500",
        **settings,
    }
    metadata = {"simulation_rows": [row]}
    prices = np.where((hour < 6) | (hour == 13), 0.05, 0.45)
    result = (
        _solve_single_row_ai(1, "1", row, metadata, (demand, pv), prices)
        if ai
        else _solve_single_row(1, "1", row, metadata, (demand, pv))
    )
    run = EnvironmentRun(
        environment_id=1, input_metadata_snapshot=metadata, result_summary={"1": result}
    )
    return run, result["series"]


@pytest.mark.parametrize("ai", [False, True])
def test_splits_a_solved_year(ai: bool) -> None:
    run, series = _solved_run(ai)
    response = build_run_battery_flows(run, "1")
    assert response is not None
    assert response.flows is not None, (response.reason, response.failed_hours)
    flows = {k: np.array(v) for k, v in response.flows.model_dump().items()}
    stored = {name: np.array(values) for name, values in series.items()}

    assert min(values.min() for values in flows.values()) >= 0.0
    assert flows["pv_to_battery"] + flows["grid_to_battery"] == pytest.approx(
        stored["battery_charge"], abs=1e-3
    )
    assert flows["battery_to_demand"] + flows["battery_to_grid"] == pytest.approx(
        stored["battery_discharge"], abs=1e-3
    )
    assert np.all(flows["grid_to_battery"] <= stored["grid_import"] + 0.02)
    assert np.all(flows["battery_to_grid"] <= stored["grid_export"] + 0.02)
    assert (stored["battery_charge"] + stored["battery_discharge"]).sum() > 0.0
    if not ai:  # the rule only charges from surplus PV and only serves demand
        assert flows["grid_to_battery"].max() == 0.0
        assert flows["battery_to_grid"].max() == 0.0


def test_does_not_split_a_year_whose_exchange_was_cut_at_the_contract() -> None:
    run, _ = _solved_run(False, powerContract="8")
    response = build_run_battery_flows(run, "1")
    assert response is not None
    assert (response.flows, response.reason) == (None, "power_balance")


def test_does_not_split_community_runs_or_runs_without_their_settings() -> None:
    run, _ = _solved_run(False)
    assert build_run_battery_flows(run, "2") is None
    run.input_metadata_snapshot = {}
    response = build_run_battery_flows(run, "1")
    assert response is not None and response.reason == "incomplete"
    run.result_summary = {"1": {"series": {}, "lec_series": {}}}
    response = build_run_battery_flows(run, "1")
    assert response is not None and response.reason == "community"
