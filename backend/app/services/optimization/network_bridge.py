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

from collections.abc import Mapping, Sequence
from typing import Any

from ezcross_engine import District, Network
from ezcross_engine.algorithms.network_milp import NetworkMILP
from ezcross_engine.results import Solution

from app.services.optimization.district_bridge import (
    _build_buildings,
    _validate_finite_float,
    _validate_label,
    _validate_positive_int,
    _validate_series,
)

_DEFAULT_PER_BUILDING_GRID_LIMIT_KW = 50.0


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
    valid_name = _validate_label(name, "name")
    valid_horizon = _validate_positive_int(horizon_hours, "horizon_hours")
    valid_substation_limit = _validate_finite_float(
        substation_limit_kw,
        "substation_limit_kw",
        min_value=0.0,
        strict_min=True,
    )

    if isinstance(district_inputs, (str, bytes, bytearray, Mapping)) or not isinstance(
        district_inputs, Sequence
    ):
        raise ValueError(
            "district_inputs must be a non-empty sequence of district dicts"
        )
    if len(district_inputs) == 0:
        raise ValueError("district_inputs must contain at least one district")

    districts: list[District] = []
    seen_districts: set[str] = set()
    for idx, d_spec in enumerate(district_inputs):
        if not isinstance(d_spec, Mapping):
            raise ValueError(
                f"district_inputs[{idx}] must be a mapping, got {type(d_spec).__name__}"
            )
        for required_key in ("name", "transformer_limit_kw", "building_inputs"):
            if required_key not in d_spec:
                raise ValueError(
                    f"district_inputs[{idx}] missing required key '{required_key}'"
                )

        d_name = _validate_label(d_spec["name"], f"district_inputs[{idx}].name")
        if d_name in seen_districts:
            raise ValueError(f"Duplicate district name '{d_name}' in network")
        seen_districts.add(d_name)

        transformer_limit = _validate_finite_float(
            d_spec["transformer_limit_kw"],
            f"district '{d_name}'.transformer_limit_kw",
            min_value=0.0,
            strict_min=True,
        )
        raw_grid_limit = d_spec.get("grid_limit_kw")
        grid_limit = (
            _validate_finite_float(
                raw_grid_limit,
                f"district '{d_name}'.grid_limit_kw",
                min_value=0.0,
                strict_min=True,
            )
            if raw_grid_limit is not None
            else _DEFAULT_PER_BUILDING_GRID_LIMIT_KW
        )

        buildings = _build_buildings(
            d_spec["building_inputs"], horizon_hours=valid_horizon
        )
        districts.append(
            District(
                name=d_name,
                buildings=tuple(buildings),
                grid_limit_kw=grid_limit,
                transformer_limit_kw=transformer_limit,
                horizon_hours=valid_horizon,
            )
        )

    return Network(
        name=valid_name,
        districts=tuple(districts),
        substation_limit_kw=valid_substation_limit,
        horizon_hours=valid_horizon,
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
    valid_import_prices = _validate_series(
        import_prices,
        "import_prices",
        min_length=network.horizon_hours,
        allow_negative=True,
    )
    # Validate export_prices even though NetworkMILP currently prices import only,
    # so malformed / non-finite tariffs fail fast at the bridge boundary.
    _validate_series(
        export_prices,
        "export_prices",
        min_length=network.horizon_hours,
        allow_negative=True,
    )
    return NetworkMILP().solve(
        network, price=valid_import_prices[: network.horizon_hours]
    )
