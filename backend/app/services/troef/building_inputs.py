"""Map environment metadata + simulation row to a TROEF runtime input."""

from __future__ import annotations

import math
from typing import Any

from app.services.troef.schemas import TroefBuildingRuntimeInput


def _as_dict(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _get_str(d: dict[str, Any], key: str, default: str = "") -> str:
    v = d.get(key)
    return v if isinstance(v, str) else default


def _get_float(d: dict[str, Any], key: str, default: float = 0.0) -> float:
    v = d.get(key)
    if v is None:
        return default
    if isinstance(v, bool):
        raise ValueError(f"Field '{key}' must be a finite number, not bool")
    if isinstance(v, (int, float)):
        parsed = float(v)
    elif isinstance(v, str):
        stripped = v.strip()
        if not stripped:
            return default
        try:
            parsed = float(stripped)
        except ValueError as exc:
            raise ValueError(
                f"Field '{key}' must be a finite number, got {v!r}"
            ) from exc
    else:
        raise ValueError(
            f"Field '{key}' must be a finite number, got {type(v).__name__}"
        )
    if not math.isfinite(parsed):
        raise ValueError(f"Field '{key}' must be finite, got {v!r}")
    return parsed


def _get_int(d: dict[str, Any], key: str, default: int = 0) -> int:
    v = d.get(key)
    if v is None:
        return default
    if isinstance(v, bool):
        raise ValueError(f"Field '{key}' must be an integer, not bool")
    if isinstance(v, int):
        return v
    parsed = _get_float(d, key, float(default))
    if not parsed.is_integer():
        raise ValueError(f"Field '{key}' must be an integer, got {v!r}")
    return int(parsed)


def map_metadata_to_runtime_input(
    *,
    environment_id: int,
    simulation_row: dict[str, Any],
    metadata: dict[str, Any],
) -> TroefBuildingRuntimeInput:
    """Map environment metadata and a simulation row to a TROEF runtime input bundle.

    - Simulation row values take precedence over canvas/metadata defaults.
    - Files are not part of it: metadata is written by clients, so a path in it is
      never read (see ``site_profiles``).
    - Dormant fields are preserved in hidden_fields without being discarded.
    """
    if not isinstance(simulation_row, dict):
        raise ValueError("simulation_row must be a mapping")
    meta = _as_dict(metadata, "metadata")
    building_info = _as_dict(meta.get("building_info"), "building_info")

    # Efficiency values in the metadata are percentages (e.g. 95.0).
    # The solver expects fractions (0..1).
    charge_eff_pct = _get_float(simulation_row, "chargeEff", 95.0)
    disch_eff_pct = _get_float(simulation_row, "dischargeEff", 95.0)
    if not (0.0 < charge_eff_pct <= 100.0):
        raise ValueError(f"Field 'chargeEff' must be in (0, 100], got {charge_eff_pct}")
    if not (0.0 < disch_eff_pct <= 100.0):
        raise ValueError(
            f"Field 'dischargeEff' must be in (0, 100], got {disch_eff_pct}"
        )

    hidden_fields: dict[str, Any] = {
        "use_thermal_demand": building_info.get("useThermalDemand", True),
        "weather_station": _get_str(
            building_info, "weatherAddress", "Eindhoven Airport"
        ),
        "retrofit_package": _get_str(building_info, "retrofitPackage", "Basecase"),
        "retrofit_parameters": _get_str(building_info, "retrofitParameters", ""),
        "bat_soc_init": _get_float(simulation_row, "socLast", 50.0),
        "bat_ramp": _get_float(simulation_row, "batteryRate", 0.0),
    }

    return TroefBuildingRuntimeInput(
        environment_id=environment_id,
        simulation_row_id=_get_str(simulation_row, "id", ""),
        sim_year=_get_int(simulation_row, "year", 2025),
        pv_factor=_get_float(simulation_row, "pvFactor", 0.0),
        bat_factor=_get_float(simulation_row, "batteryCapacity", 0.0),
        bat_cycle=_get_int(simulation_row, "batteryCycle", 1),
        soc_max=_get_float(simulation_row, "socMax", 90.0),
        soc_min=_get_float(simulation_row, "socMin", 0.0),
        soc_last=_get_float(simulation_row, "socLast", 50.0),
        sim_power_use=_get_float(simulation_row, "batteryUse", 100.0),
        sim_power_contract=_get_float(simulation_row, "powerContract", 0.0),
        bat_cap=_get_float(simulation_row, "batteryScale", 1.0),
        bat_lim_rate=_get_float(simulation_row, "batteryRate", 0.0),
        bat_ch_eff=charge_eff_pct / 100.0,
        bat_disch_eff=disch_eff_pct / 100.0,
        hidden_fields=hidden_fields,
    )
