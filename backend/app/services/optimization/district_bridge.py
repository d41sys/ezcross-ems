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

import math
import numbers
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

import numpy as np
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

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_ALGORITHM_ID_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_-]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_]{0,63})*$"
)


def _validate_label(value: Any, field_name: str) -> str:
    """Validate a non-empty string label free of control characters and NUL bytes."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string, got {type(value).__name__}")
    if _CONTROL_CHAR_RE.search(value):
        raise ValueError(f"{field_name} must not contain control characters")
    if not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _unique_label(label: str, seen: set[str]) -> str:
    """Return ``label``, suffixed ``#2``, ``#3``… if taken, and record it in ``seen``.

    DB names are not unique, but the engine keys per-entity state by name, so
    duplicates would silently share state; rename instead of rejecting.
    """
    unique = label
    n = 2
    while unique in seen:
        unique = f"{label}#{n}"
        n += 1
    seen.add(unique)
    return unique


def _validate_positive_int(value: Any, field_name: str) -> int:
    """Validate a strict positive integer (rejecting booleans and floats)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{field_name} must be a positive integer, got {type(value).__name__}"
        )
    if value <= 0:
        raise ValueError(f"{field_name} must be positive, got {value}")
    return value


def _validate_finite_float(
    value: Any,
    field_name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> float:
    """Validate a finite real number (rejecting booleans, NaN, and ±Inf)."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(
            f"{field_name} must be a finite number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{field_name} must be > {min_value}, got {result}")
        if not strict_min and result < min_value:
            raise ValueError(f"{field_name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{field_name} must be <= {max_value}, got {result}")
    return 0.0 if result == 0.0 else result


def _validate_series(
    values: Any,
    field_name: str,
    *,
    expected_length: int | None = None,
    min_length: int = 1,
    allow_negative: bool = False,
) -> tuple[float, ...]:
    """Validate a 1-D numeric sequence and return a defensive tuple of floats."""
    if isinstance(values, (str, bytes, bytearray, Mapping)):
        raise ValueError(
            f"{field_name} must be a 1-D numeric sequence, got {type(values).__name__}"
        )
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            raise ValueError(f"{field_name} must be 1-D, got {values.ndim}-D array")
        items: Sequence[Any] = values.tolist()
    elif isinstance(values, Sequence):
        items = values
    else:
        raise ValueError(
            f"{field_name} must be a 1-D numeric sequence, got {type(values).__name__}"
        )

    length = len(items)
    if expected_length is not None and length != expected_length:
        raise ValueError(
            f"{field_name} length must equal {expected_length}, got {length}"
        )
    if length < min_length:
        raise ValueError(
            f"{field_name} must contain at least {min_length} element(s), got {length}"
        )

    min_val = None if allow_negative else 0.0
    return tuple(
        _validate_finite_float(v, f"{field_name}[{idx}]", min_value=min_val)
        for idx, v in enumerate(items)
    )


def _validate_algorithm_id(algorithm: Any) -> str:
    """Validate an engine algorithm slug or dotted class path."""
    label = _validate_label(algorithm, "algorithm")
    if not _ALGORITHM_ID_RE.match(label):
        raise ValueError(f"Malformed algorithm identifier: {label!r}")
    return label


def _build_battery(building_name: str, battery_spec: Any) -> Battery | None:
    """Validate and construct a ``Battery`` from a building's battery dict."""
    if battery_spec is None:
        return None
    if not isinstance(battery_spec, Mapping):
        raise ValueError(
            f"Building '{building_name}' battery must be a mapping or None, "
            f"got {type(battery_spec).__name__}"
        )

    prefix = f"Building '{building_name}' battery"
    capacity_kwh = _validate_finite_float(
        battery_spec.get("capacity_kwh", 0.0),
        f"{prefix}.capacity_kwh",
        min_value=0.0,
    )
    if capacity_kwh == 0.0:
        return None

    for required_key in ("max_charge_kw", "max_discharge_kw"):
        if required_key not in battery_spec:
            raise ValueError(f"{prefix}.{required_key} is required when capacity > 0")

    max_charge_kw = _validate_finite_float(
        battery_spec["max_charge_kw"],
        f"{prefix}.max_charge_kw",
        min_value=0.0,
        strict_min=True,
    )
    max_discharge_kw = _validate_finite_float(
        battery_spec["max_discharge_kw"],
        f"{prefix}.max_discharge_kw",
        min_value=0.0,
        strict_min=True,
    )
    charge_efficiency = _validate_finite_float(
        battery_spec.get("charge_efficiency", 0.95),
        f"{prefix}.charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    discharge_efficiency = _validate_finite_float(
        battery_spec.get("discharge_efficiency", 0.95),
        f"{prefix}.discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    soc_min = _validate_finite_float(
        battery_spec.get("soc_min", 0.1),
        f"{prefix}.soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _validate_finite_float(
        battery_spec.get("soc_max", 0.9),
        f"{prefix}.soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    soc_initial = _validate_finite_float(
        battery_spec.get("soc_initial", 0.5),
        f"{prefix}.soc_initial",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(f"{prefix}.soc_min ({soc_min}) must be <= soc_max ({soc_max})")
    if not (soc_min <= soc_initial <= soc_max):
        raise ValueError(
            f"{prefix}.soc_initial ({soc_initial}) must be within "
            f"[{soc_min}, {soc_max}]"
        )
    max_cycles_per_day = _validate_finite_float(
        battery_spec.get("max_cycles_per_day", 1.0),
        f"{prefix}.max_cycles_per_day",
        min_value=0.0,
        strict_min=True,
    )

    return Battery(
        name=f"{building_name}-bess",
        capacity_kwh=capacity_kwh,
        max_charge_kw=max_charge_kw,
        max_discharge_kw=max_discharge_kw,
        charge_efficiency=charge_efficiency,
        discharge_efficiency=discharge_efficiency,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_initial=soc_initial,
        max_cycles_per_day=max_cycles_per_day,
    )


def _build_buildings(building_inputs: Any, *, horizon_hours: int) -> list[Building]:
    """Validate and construct engine ``Building`` objects without mutating input."""
    if isinstance(building_inputs, (str, bytes, bytearray, Mapping)) or not isinstance(
        building_inputs, Sequence
    ):
        raise ValueError(
            "building_inputs must be a non-empty sequence of building dicts"
        )
    if len(building_inputs) == 0:
        raise ValueError("building_inputs must contain at least one building")

    buildings: list[Building] = []
    seen_names: set[str] = set()
    for idx, spec in enumerate(building_inputs):
        if not isinstance(spec, Mapping):
            raise ValueError(
                f"building_inputs[{idx}] must be a mapping, got {type(spec).__name__}"
            )
        for required_key in ("name", "demand", "pv"):
            if required_key not in spec:
                raise ValueError(
                    f"building_inputs[{idx}] missing required key '{required_key}'"
                )

        b_name = _unique_label(
            _validate_label(spec["name"], f"building_inputs[{idx}].name"), seen_names
        )

        demand = _validate_series(
            spec["demand"],
            f"building '{b_name}' demand",
            expected_length=horizon_hours,
            allow_negative=False,
        )
        pv = _validate_series(
            spec["pv"],
            f"building '{b_name}' pv",
            expected_length=horizon_hours,
            allow_negative=False,
        )
        battery = _build_battery(b_name, spec.get("battery"))
        buildings.append(
            Building(
                name=b_name,
                energy_profile=EnergyProfile(values=demand),
                pv_generation=EnergyProfile(values=pv)
                if any(v > 0.0 for v in pv)
                else None,
                battery=battery,
            )
        )
    return buildings


def _series(
    kind: str,
    values: Sequence[float],
    *,
    unit: str,
    cadence_minutes: int = 60,
) -> TimeSeries:
    """Build a validated engine ``TimeSeries`` from a sequence of finite floats."""
    valid_kind = _validate_label(kind, "kind")
    valid_unit = _validate_label(unit, "unit")
    valid_cadence = _validate_positive_int(cadence_minutes, "cadence_minutes")
    valid_values = _validate_series(
        values, valid_kind, min_length=1, allow_negative=True
    )
    start = datetime(2021, 1, 1)
    return TimeSeries(
        timestamps=tuple(
            start + timedelta(minutes=valid_cadence * i)
            for i in range(len(valid_values))
        ),
        values=valid_values,
        unit=valid_unit,
        cadence_minutes=valid_cadence,
        kind=valid_kind,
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
    valid_name = _validate_label(name, "name")
    valid_horizon = _validate_positive_int(horizon_hours, "horizon_hours")
    valid_grid_limit = _validate_finite_float(
        grid_limit_kw, "grid_limit_kw", min_value=0.0, strict_min=True
    )
    valid_transformer_limit = (
        _validate_finite_float(
            transformer_limit_kw,
            "transformer_limit_kw",
            min_value=0.0,
            strict_min=True,
        )
        if transformer_limit_kw is not None
        else None
    )

    buildings = _build_buildings(building_inputs, horizon_hours=valid_horizon)

    return District(
        name=valid_name,
        buildings=tuple(buildings),
        grid_limit_kw=valid_grid_limit,
        transformer_limit_kw=valid_transformer_limit,
        horizon_hours=valid_horizon,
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
    valid_algorithm = _validate_algorithm_id(algorithm)
    district = build_district(
        name=name,
        building_inputs=building_inputs,
        grid_limit_kw=grid_limit_kw,
        transformer_limit_kw=transformer_limit_kw,
        horizon_hours=horizon_hours,
    )
    valid_import_prices = _validate_series(
        import_prices,
        "import_prices",
        min_length=district.horizon_hours,
        allow_negative=True,
    )
    valid_export_prices = _validate_series(
        export_prices,
        "export_prices",
        min_length=district.horizon_hours,
        allow_negative=True,
    )

    # Aggregate demand/PV for the ForecastBundle using compensated summation
    # over the validated Building models (never mutating or re-reading raw input).
    agg_demand: list[float] = []
    agg_pv: list[float] = []
    for t in range(district.horizon_hours):
        try:
            d_sum = math.fsum(b.energy_profile.values[t] for b in district.buildings)
        except OverflowError as exc:
            raise ValueError(f"Aggregate demand at hour {t} is not finite") from exc
        try:
            p_sum = math.fsum(
                b.pv_generation.values[t] if b.pv_generation is not None else 0.0
                for b in district.buildings
            )
        except OverflowError as exc:
            raise ValueError(f"Aggregate PV at hour {t} is not finite") from exc
        agg_demand.append(d_sum)
        agg_pv.append(p_sum)

    forecasts = ForecastBundle(
        demand=_series("electric_demand", agg_demand, unit="kW"),
        pv=_series("pv_generation", agg_pv, unit="kW"),
        price=_series(
            "price", valid_import_prices[: district.horizon_hours], unit="EUR/kWh"
        ),
        pricing_export=_series(
            "export_price",
            valid_export_prices[: district.horizon_hours],
            unit="EUR/kWh",
        ),
    )
    scenario = Scenario(
        name=district.name,
        district=district,
        forecasts=forecasts,
        horizon_hours=district.horizon_hours,
    )
    return run_optimization(scenario, algorithm=valid_algorithm, fallback_on_error=True)
