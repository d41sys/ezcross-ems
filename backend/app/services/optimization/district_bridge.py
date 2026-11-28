"""Bridge from backend ORM models to the ezcross-engine District optimiser.

Option B integration: instead of the backend's single-environment
``ProblemInputs`` stack, build a true multi-building ``District`` and call
``ezcross_engine.run_optimization``. This unlocks LEC-level algorithms such as
``district_milp`` (shared-transformer coordination) and means any NEW algorithm
registered in ``ezcross_engine`` is automatically usable from the app — no
backend code change required.

The bridge is intentionally self-contained: it consumes the per-building
demand/PV series the simulation runner already computes, so it adds no new DB
queries.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ezcross_engine import (
    Building,
    District,
    ForecastBundle,
    Scenario,
    run_optimization,
)
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import Solution
from ezcross_engine.timeseries import TimeSeries


def _series(
    kind: str, values: list[float], *, unit: str, cadence_minutes: int = 60
) -> TimeSeries:
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(
            start + timedelta(minutes=cadence_minutes * i) for i in range(len(values))
        ),
        values=tuple(float(v) for v in values),
        unit=unit,
        cadence_minutes=cadence_minutes,
        kind=kind,
    )


def build_district(
    *,
    name: str,
    building_inputs: list[dict[str, Any]],
    grid_limit_kw: float,
    transformer_limit_kw: float | None,
    horizon_hours: int,
) -> District:
    """Construct an engine ``District`` from per-building input dicts.

    Each ``building_inputs`` entry must contain:
        - ``name``: str
        - ``demand``: list[float] (kWh/h, length == horizon_hours)
        - ``pv``: list[float]     (kWh/h, length == horizon_hours)
        - ``battery``: dict | None with keys capacity_kwh, max_charge_kw,
          max_discharge_kw, charge_efficiency, discharge_efficiency,
          soc_min, soc_max, soc_initial, max_cycles_per_day
    """
    buildings: list[Building] = []
    for spec in building_inputs:
        battery_spec = spec.get("battery")
        battery = None
        if battery_spec and battery_spec.get("capacity_kwh", 0.0) > 0.0:
            battery = Battery(
                name=f"{spec['name']}-bess",
                capacity_kwh=float(battery_spec["capacity_kwh"]),
                max_charge_kw=float(battery_spec["max_charge_kw"]),
                max_discharge_kw=float(battery_spec["max_discharge_kw"]),
                charge_efficiency=float(battery_spec.get("charge_efficiency", 0.95)),
                discharge_efficiency=float(
                    battery_spec.get("discharge_efficiency", 0.95)
                ),
                soc_min=float(battery_spec.get("soc_min", 0.1)),
                soc_max=float(battery_spec.get("soc_max", 0.9)),
                soc_initial=float(battery_spec.get("soc_initial", 0.5)),
                max_cycles_per_day=float(battery_spec.get("max_cycles_per_day", 1.0)),
            )
        buildings.append(
            Building(
                name=spec["name"],
                energy_profile=EnergyProfile(values=tuple(spec["demand"])),
                pv_generation=EnergyProfile(values=tuple(spec["pv"]))
                if any(spec["pv"])
                else None,
                battery=battery,
            )
        )

    return District(
        name=name,
        buildings=tuple(buildings),
        grid_limit_kw=grid_limit_kw,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=horizon_hours,
    )


def run_district_optimization(
    *,
    name: str,
    building_inputs: list[dict[str, Any]],
    grid_limit_kw: float,
    transformer_limit_kw: float | None,
    horizon_hours: int,
    import_prices: list[float],
    export_prices: list[float],
    algorithm: str,
) -> Solution:
    """Build a District+Scenario and solve via the engine.

    Returns the engine ``Solution`` (caller adapts ``.dispatch`` / ``.kpis``).
    """
    district = build_district(
        name=name,
        building_inputs=building_inputs,
        grid_limit_kw=grid_limit_kw,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=horizon_hours,
    )

    # Aggregate demand/PV for the ForecastBundle (engine slices per scenario;
    # DistrictMILP reads per-building profiles directly from each Building).
    agg_demand = [
        sum(b["demand"][t] for b in building_inputs) for t in range(horizon_hours)
    ]
    agg_pv = [sum(b["pv"][t] for b in building_inputs) for t in range(horizon_hours)]

    forecasts = ForecastBundle(
        demand=_series("electric_demand", agg_demand, unit="kW"),
        pv=_series("pv_generation", agg_pv, unit="kW"),
        price=_series("price", import_prices[:horizon_hours], unit="EUR/kWh"),
        pricing_export=_series(
            "export_price", export_prices[:horizon_hours], unit="EUR/kWh"
        ),
    )
    scenario = Scenario(
        name=name,
        district=district,
        forecasts=forecasts,
        horizon_hours=horizon_hours,
    )
    return run_optimization(scenario, algorithm=algorithm, fallback_on_error=True)
