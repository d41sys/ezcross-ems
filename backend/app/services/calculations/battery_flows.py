"""Split a run's battery power by direction: from PV or grid, to demand or grid.

A run stores one charge and one discharge series, so where the energy came from is not
measured. The split follows a fixed convention: PV serves demand first, then the battery,
then the grid; the rest of the charge comes from the grid; the battery serves demand
first and exports what is left. It is only given for a run whose stored hours add up.
"""

from __future__ import annotations

from typing import Any, Literal

import numpy as np

SocUnit = Literal["fraction", "kwh"]

_POWER_SERIES = (
    "demand",
    "pv",
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
)
# Stored power has two decimals, so every series can be off by half of the last one.
_POWER_ROUNDING_KW = 0.005
_FLOAT_NOISE = 1e-6


def split_battery_flows(
    series: dict[str, Any],
    *,
    capacity_kwh: float,
    charge_efficiency: float,
    discharge_efficiency: float,
    soc_unit: SocUnit,
    soc_start: float | None = None,
) -> dict[str, Any]:
    """Return the four battery flows [kW] of an hourly run, or why there are none.

    Args:
        series: Stored hourly series of the run; ``pv_curtailed`` is optional.
        capacity_kwh: Installed battery capacity.
        charge_efficiency: Fraction of the charged energy that is stored.
        discharge_efficiency: Fraction of the released energy that is delivered.
        soc_unit: Whether ``soc`` holds fractions of the capacity or kWh.
        soc_start: SoC fraction before the first hour. Only runs that store it keep
            four decimals of a fractional SoC; older ones have two.

    Returns:
        ``{"flows", "reason", "failed_hours"}``. ``flows`` is None when a check failed;
        ``reason`` names it and ``failed_hours`` counts the hours that did not pass.
    """
    names = [*_POWER_SERIES, *(["pv_curtailed"] if "pv_curtailed" in series else [])]
    power: dict[str, np.ndarray] = {}
    for name in [*names, "soc"]:
        values = _hourly(series.get(name))
        if values is None or values.size != len(series["demand"]):
            return _not_split("incomplete", 0)
        power[name] = values
    soc = power["soc"]

    demand, charge, discharge = (
        power["demand"],
        power["battery_charge"],
        power["battery_discharge"],
    )
    grid_import, grid_export = power["grid_import"], power["grid_export"]
    pv = power["pv"] - power.get("pv_curtailed", 0.0)

    tolerance_kw = _POWER_ROUNDING_KW * len(names) + _FLOAT_NOISE
    imbalance = pv + grid_import + discharge - demand - charge - grid_export
    unbalanced = np.abs(imbalance) > tolerance_kw
    if unbalanced.any():
        return _not_split("power_balance", int(unbalanced.sum()))

    kwh_per_soc = capacity_kwh if soc_unit == "fraction" else 1.0
    soc_rounding = 1e-4 if soc_unit == "fraction" and soc_start is not None else 0.01
    stored = soc * kwh_per_soc
    before = np.concatenate(
        ([stored[0] if soc_start is None else soc_start * capacity_kwh], stored[:-1])
    )
    flow = charge * charge_efficiency - discharge / discharge_efficiency
    drift = np.abs(stored - before - flow)
    if soc_start is None:
        drift[0] = 0.0  # nothing says how full the battery was before the first hour
    tolerance_kwh = (
        soc_rounding * kwh_per_soc
        + _POWER_ROUNDING_KW * (charge_efficiency + 1.0 / discharge_efficiency)
        + _FLOAT_NOISE
    )
    drifting = drift > tolerance_kwh
    if drifting.any():
        return _not_split("battery_energy", int(drifting.sum()))

    # What rounding leaves over stays on the PV and demand side, so that the grid never
    # gives the battery more than it delivered, nor gets more than it received.
    surplus = np.maximum(0.0, pv - demand)
    deficit = np.maximum(0.0, demand - pv)
    grid_to_battery = np.minimum(np.maximum(0.0, charge - surplus), grid_import)
    battery_to_grid = np.minimum(np.maximum(0.0, discharge - deficit), grid_export)
    pv_to_battery = charge - grid_to_battery
    battery_to_demand = discharge - battery_to_grid
    # Left over by more than rounding: the battery charged and discharged in that hour.
    both = (pv_to_battery > surplus + tolerance_kw) | (
        battery_to_demand > deficit + tolerance_kw
    )
    if both.any():
        return _not_split("both_directions", int(both.sum()))

    return {
        "flows": {
            "pv_to_battery": _rounded(pv_to_battery),
            "grid_to_battery": _rounded(grid_to_battery),
            "battery_to_demand": _rounded(battery_to_demand),
            "battery_to_grid": _rounded(battery_to_grid),
        },
        "reason": None,
        "failed_hours": 0,
    }


def _hourly(values: Any) -> np.ndarray | None:
    """A stored series as an array, or None when it cannot be used."""
    if not isinstance(values, list) or not values:
        return None
    try:
        array = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if array.ndim != 1 or not np.all(np.isfinite(array)) or np.any(array < 0.0):
        return None
    return array


def _not_split(reason: str, failed_hours: int) -> dict[str, Any]:
    return {"flows": None, "reason": reason, "failed_hours": failed_hours}


def _rounded(values: np.ndarray) -> list[float]:
    result: list[float] = np.round(values, 4).tolist()
    return result
