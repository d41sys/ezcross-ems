"""Bridge from backend ORM to the ezcross-engine Network optimiser.

Extends the district_bridge concept to the network level: instead of per-building
inputs → District, this accepts per-district inputs (each containing per-building
data) → Network → NetworkMILP.solve(). Supports the NETWORK simulation scope
(multi-LEC optimisation under one substation).

Each district_input is a dict with:
    - ``name``: district label
    - ``transformer_limit_kw``: MV/LV capacity for this district
    - ``building_inputs``: list of per-building dicts (same structure as
      district_bridge's building_inputs: name/demand/pv/battery)
"""

from __future__ import annotations

from typing import Any

from ezcross_engine import Building, District, Network
from ezcross_engine.algorithms.network_milp import NetworkMILP
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import Solution


def build_network(
    *,
    name: str,
    district_inputs: list[dict[str, Any]],
    substation_limit_kw: float,
    horizon_hours: int,
) -> Network:
    """Construct an engine ``Network`` from per-district building inputs.

    Each ``district_inputs`` entry must contain:
        - ``name``: str
        - ``transformer_limit_kw``: float
        - ``building_inputs``: list of per-building dicts — each with keys
          ``name`` (str), ``demand`` (list[float]), ``pv`` (list[float]),
          ``battery`` (dict | None with capacity_kwh, max_charge_kw, etc.)
    """
    districts: list[District] = []
    for d_spec in district_inputs:
        buildings: list[Building] = []
        for b_spec in d_spec["building_inputs"]:
            battery_spec = b_spec.get("battery")
            battery = None
            if battery_spec and battery_spec.get("capacity_kwh", 0.0) > 0.0:
                battery = Battery(
                    name=f"{b_spec['name']}-bess",
                    capacity_kwh=float(battery_spec["capacity_kwh"]),
                    max_charge_kw=float(battery_spec["max_charge_kw"]),
                    max_discharge_kw=float(battery_spec["max_discharge_kw"]),
                    charge_efficiency=float(
                        battery_spec.get("charge_efficiency", 0.95)
                    ),
                    discharge_efficiency=float(
                        battery_spec.get("discharge_efficiency", 0.95)
                    ),
                    soc_min=float(battery_spec.get("soc_min", 0.1)),
                    soc_max=float(battery_spec.get("soc_max", 0.9)),
                    soc_initial=float(battery_spec.get("soc_initial", 0.5)),
                    max_cycles_per_day=float(
                        battery_spec.get("max_cycles_per_day", 1.0)
                    ),
                )
            buildings.append(
                Building(
                    name=b_spec["name"],
                    energy_profile=EnergyProfile(values=tuple(b_spec["demand"])),
                    pv_generation=EnergyProfile(values=tuple(b_spec["pv"]))
                    if any(b_spec["pv"])
                    else None,
                    battery=battery,
                )
            )
        districts.append(
            District(
                name=d_spec["name"],
                buildings=tuple(buildings),
                grid_limit_kw=50.0,  # per-building grid limit (not constrained here)
                transformer_limit_kw=float(d_spec["transformer_limit_kw"]),
                horizon_hours=horizon_hours,
            )
        )
    return Network(
        name=name,
        districts=tuple(districts),
        substation_limit_kw=substation_limit_kw,
        horizon_hours=horizon_hours,
    )


def run_network_optimization(
    *,
    name: str,
    district_inputs: list[dict[str, Any]],
    substation_limit_kw: float,
    horizon_hours: int,
    import_prices: list[float],
    export_prices: list[float],
) -> Solution:
    """Build a Network and solve via NetworkMILP.

    ``export_prices`` is accepted for signature parity with district_bridge;
    NetworkMILP currently prices substation import only.

    Returns the engine ``Solution`` (caller adapts ``.dispatch`` / ``.kpis``).
    """
    network = build_network(
        name=name,
        district_inputs=district_inputs,
        substation_limit_kw=substation_limit_kw,
        horizon_hours=horizon_hours,
    )
    return NetworkMILP().solve(network, price=tuple(import_prices[:horizon_hours]))
