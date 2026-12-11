"""
Optimal asset sizing recommendations based on demand profiles.
All pure functions — no DB calls.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

# Module-level defaults (fallback when no config supplied)
_DEFAULT_SOLAR_YIELD_KWH_KWP: float = 950.0  # kWh/kWp/year (NL average)
_DEFAULT_ROOF_DENSITY_KWP_M2: float = 0.15  # kWp/m²
_DEFAULT_M2_PER_CHARGER: float = 150.0
_M2_PER_CHARGER: MappingProxyType[str, float] = MappingProxyType(
    {
        "office": 100.0,  # 1 per 100m2
        "retail": 200.0,
        "residential": 80.0,
        "industrial": 300.0,
    }
)


def _normalize_zero(value: float) -> float:
    """Normalize -0.0 to 0.0 for deterministic, JSON-safe outputs."""
    return 0.0 if value == 0.0 else value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    exclusive_min: float | None = None,
) -> float:
    """Validate that *value* is a finite non-bool real number meeting bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} is out of finite float range") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if exclusive_min is not None and result <= exclusive_min:
        raise ValueError(f"{name} must be > {exclusive_min}, got {result}")
    return _normalize_zero(result)


def _ensure_finite_output(value: float, name: str) -> float:
    """Verify a computed float is finite and normalize -0.0."""
    if not math.isfinite(value):
        raise ValueError(f"{name} produced a non-finite result: {value!r}")
    return _normalize_zero(value)


def _require_non_empty_str(value: Any, name: str) -> str:
    """Validate that *value* is a non-empty string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _get_sizing_config(config: CalculationConfig | None) -> Mapping[str, Any]:
    """Safely extract optional sizing config mapping without mutating caller input."""
    if config is None:
        return {}
    if not isinstance(config, Mapping):
        raise ValueError(
            f"config must be a mapping or None, got {type(config).__name__}"
        )
    sizing_cfg = config.get("sizing")
    if sizing_cfg is None:
        return {}
    if not isinstance(sizing_cfg, Mapping):
        raise ValueError(
            f"config.sizing must be a mapping, got {type(sizing_cfg).__name__}"
        )
    return sizing_cfg


def recommend_solar_pv(
    annual_electricity_kwh: float,
    roof_area_m2: float = 200.0,
    config: CalculationConfig | None = None,
) -> float:
    """Recommend solar PV capacity (kW) to cover ~80% of electricity demand."""
    demand = _require_finite_float(annual_electricity_kwh, "annual_electricity_kwh")
    roof = _require_finite_float(roof_area_m2, "roof_area_m2", min_value=0.0)
    sizing_cfg = _get_sizing_config(config)

    solar_yield = (
        _require_finite_float(
            sizing_cfg["solar_yield_kwh_kwp"],
            "config.sizing.solar_yield_kwh_kwp",
            exclusive_min=0.0,
        )
        if "solar_yield_kwh_kwp" in sizing_cfg
        else _DEFAULT_SOLAR_YIELD_KWH_KWP
    )
    roof_density = (
        _require_finite_float(
            sizing_cfg["roof_density_kwp_m2"],
            "config.sizing.roof_density_kwp_m2",
            exclusive_min=0.0,
        )
        if "roof_density_kwp_m2" in sizing_cfg
        else _DEFAULT_ROOF_DENSITY_KWP_M2
    )

    if demand <= 0.0:
        return 0.0

    target_kwh = _ensure_finite_output(demand * 0.8, "target_kwh")
    capacity_kwp = _ensure_finite_output(target_kwh / solar_yield, "capacity_kwp")
    max_by_roof = _ensure_finite_output(roof * roof_density, "max_by_roof")
    return _ensure_finite_output(round(min(capacity_kwp, max_by_roof), 1), "solar_pv")


def recommend_battery(peak_demand_kw: float, solar_capacity_kwp: float) -> float:
    """Recommend battery capacity (kWh) for peak shaving."""
    peak = _require_finite_float(peak_demand_kw, "peak_demand_kw", min_value=0.0)
    solar = _require_finite_float(
        solar_capacity_kwp, "solar_capacity_kwp", min_value=0.0
    )
    # 2h of peak demand OR cover solar surplus
    peak_kwh = _ensure_finite_output(peak * 2.0, "peak_battery_kwh")
    solar_kwh = _ensure_finite_output(solar * 1.5, "solar_battery_kwh")
    return _ensure_finite_output(round(max(peak_kwh, solar_kwh), 1), "battery_kwh")


def recommend_heat_pump(
    peak_heating_kw: float,
    building_type: str = "office",
) -> float:
    """Recommend heat pump capacity (kW thermal)."""
    peak = _require_finite_float(peak_heating_kw, "peak_heating_kw")
    _require_non_empty_str(building_type, "building_type")
    # Size to 90% of design load (10% covered by backup)
    if peak <= 0.0:
        return 0.0
    return _ensure_finite_output(round(peak * 0.9, 1), "heat_pump_kw")


def recommend_ev_chargers(floor_area_m2: float, building_type: str) -> int:
    """Recommend number of EV chargers."""
    area = _require_finite_float(floor_area_m2, "floor_area_m2", min_value=0.0)
    bt = _require_non_empty_str(building_type, "building_type").lower()
    area_per_charger = _M2_PER_CHARGER.get(bt, _DEFAULT_M2_PER_CHARGER)
    raw_count = _ensure_finite_output(area / area_per_charger, "ev_charger_count")
    return max(1, int(raw_count))
