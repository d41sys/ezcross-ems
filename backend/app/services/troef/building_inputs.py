"""Map environment metadata + simulation row to a TROEF runtime input."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from app.services.troef.schemas import TroefBuildingRuntimeInput

# Re-export — callers may import TroefBuildingRuntimeInput from here directly.
__all__ = [
    "TroefBuildingRuntimeInput",
    "map_metadata_to_runtime",
    "map_metadata_to_runtime_input",
]

# Paths to default CSV files used when no uploaded file is available.
# Points to the bundled real_milp fixtures (8760 hourly rows).
_FIXTURES_DIR = (
    Path(__file__).resolve().parent.parent.parent.parent / "fixtures" / "real_milp"
)
DEFAULT_DEMAND_CSV = str(_FIXTURES_DIR / "demand_kw.csv")
DEFAULT_PRODUCTION_CSV = str(_FIXTURES_DIR / "pv_kw.csv")
DEFAULT_PRICE_CSV = str(
    _FIXTURES_DIR / "demand_kw.csv"
)  # price not used by runner; reuse demand as placeholder


def _get_str(d: dict[str, Any], key: str, default: str = "") -> str:
    v = d.get(key)
    return v if isinstance(v, str) else default


def _get_float(d: dict[str, Any], key: str, default: float = 0.0) -> float:
    v = d.get(key)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return default
    return default


def _get_int(d: dict[str, Any], key: str, default: int = 0) -> int:
    return int(_get_float(d, key, float(default)))


def map_metadata_to_runtime_input(
    *,
    environment_id: int,
    simulation_row: dict[str, Any],
    metadata: dict[str, Any],
) -> TroefBuildingRuntimeInput:
    """Map environment metadata and a simulation row to a TROEF runtime input bundle.

    - Simulation row values take precedence over canvas/metadata defaults.
    - Uploaded CSV paths are used when available; default files are used otherwise.
    - Dormant fields are preserved in hidden_fields without being discarded.
    """
    building_info: dict[str, Any] = metadata.get("building_info") or {}
    asset_files: dict[str, Any] = metadata.get("asset_files") or {}

    demand_upload = asset_files.get("electricity_demand_csv") or {}
    pv_upload = asset_files.get("pv_generation_csv") or {}

    demand_csv_path = _get_str(demand_upload, "path") or DEFAULT_DEMAND_CSV
    pv_csv_path = _get_str(pv_upload, "path") or DEFAULT_PRODUCTION_CSV

    # Efficiency values in the metadata are percentages (e.g. 95.0).
    # The solver expects fractions (0..1).
    charge_eff_pct = _get_float(simulation_row, "chargeEff", 95.0)
    disch_eff_pct = _get_float(simulation_row, "dischargeEff", 95.0)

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
        demand_csv_path=demand_csv_path,
        pv_csv_path=pv_csv_path,
        price_csv_path=DEFAULT_PRICE_CSV,
        hidden_fields=hidden_fields,
    )


# ---------------------------------------------------------------------------
# New-style mapper — used by T4+ (simulation_row_id lookup, "filePath" keys)
# ---------------------------------------------------------------------------

# Env-var overrideable fallback paths (new-style naming, per T4 spec)
_DEFAULT_DEMAND_PATH: str = os.getenv("TROEF_DEFAULT_DEMAND_PATH", DEFAULT_DEMAND_CSV)
_DEFAULT_PV_PATH: str = os.getenv("TROEF_DEFAULT_PV_PATH", DEFAULT_PRODUCTION_CSV)
_DEFAULT_PRICE_PATH: str = os.getenv("TROEF_DEFAULT_PRICE_PATH", DEFAULT_PRICE_CSV)


def map_metadata_to_runtime(
    *,
    metadata: dict[str, Any],
    simulation_row_id: str,
    environment_id: int,
) -> TroefBuildingRuntimeInput:
    """Map environment metadata JSON + a simulation row id to TroefBuildingRuntimeInput.

    Priority:
    - Simulation row values override asset/card defaults.
    - Uploaded ``filePath`` values override the default CSV file paths.
    - Dormant fields (``batSocInit``, ``batRamp``, building metadata) go into
      ``hidden_fields`` so nothing is silently discarded.

    Raises:
        ValueError: when *simulation_row_id* is not found in ``metadata``.
    """
    # ── Locate the requested simulation row ──────────────────────────────────
    rows: list[dict[str, Any]] = metadata.get("simulation_rows") or []
    row = next((r for r in rows if r.get("id") == simulation_row_id), None)
    if row is None:
        raise ValueError(f"Simulation row '{simulation_row_id}' not found in metadata")

    # ── Resolve CSV file paths (uploaded > env-var default) ──────────────────
    asset_files: dict[str, Any] = metadata.get("asset_files") or {}
    demand_csv = (asset_files.get("electricity_demand_csv") or {}).get(
        "filePath"
    ) or _DEFAULT_DEMAND_PATH
    pv_csv = (asset_files.get("pv_generation_csv") or {}).get(
        "filePath"
    ) or _DEFAULT_PV_PATH
    price_csv = _DEFAULT_PRICE_PATH

    # ── Collect hidden / dormant fields ──────────────────────────────────────
    hidden: dict[str, Any] = {}
    if row.get("batSocInit") is not None:
        hidden["bat_soc_init"] = float(row["batSocInit"])
    if row.get("batRamp") is not None:
        hidden["bat_ramp"] = float(row["batRamp"])

    building_info: dict[str, Any] = metadata.get("building_info") or {}
    if building_info.get("useThermalDemand") is not None:
        hidden["use_thermal_demand"] = building_info["useThermalDemand"]
    if building_info.get("weatherAddress"):
        hidden["weather_station"] = building_info["weatherAddress"]
    if building_info.get("retrofitPackage"):
        hidden["retrofit_package"] = building_info["retrofitPackage"]
    if building_info.get("retrofitParameters"):
        hidden["retrofit_parameters"] = building_info["retrofitParameters"]

    return TroefBuildingRuntimeInput(
        environment_id=environment_id,
        simulation_row_id=simulation_row_id,
        sim_year=_get_int(row, "simYear", 2024),
        pv_factor=_get_float(row, "pvFactor", 1.0),
        bat_factor=_get_float(row, "batFactor", 1.0),
        bat_cycle=_get_int(row, "batCycle", 0),
        soc_max=_get_float(row, "socMax", 0.9),
        soc_min=_get_float(row, "socMin", 0.1),
        soc_last=_get_float(row, "socLast", 0.5),
        sim_power_use=_get_float(row, "simPowerUse", 5.0),
        sim_power_contract=_get_float(row, "simPowerContract", 10.0),
        bat_cap=_get_float(row, "batCap", 0.0),
        bat_lim_rate=_get_float(row, "batLimRate", 0.0),
        bat_ch_eff=_get_float(row, "batChEff", 0.95),
        bat_disch_eff=_get_float(row, "batDischEff", 0.95),
        demand_csv_path=demand_csv,
        pv_csv_path=pv_csv,
        price_csv_path=price_csv,
        hidden_fields=hidden,
    )
