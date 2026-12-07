from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

CaptureDict = Mapping[str, Any]

TRACKED_FIELDS: tuple[tuple[str, str], ...] = (
    ("building_name", "Building Name"),
    ("group_buildings", "Group Buildings"),
    ("weather_address", "Weather Address"),
    ("is_thermal", "Is Thermal"),
    ("model_to_simulation", "Model"),
    ("retrofit_package", "Retrofit Package"),
    ("retrofit_params", "Retrofit Params"),
    ("power_contract_kw", "Power Contract (kW)"),
    ("pv_factor", "PV Factor"),
    ("battery_capacity_kwh", "Battery Capacity (kWh)"),
    ("battery_limit_kw", "Battery Limit (kW)"),
    ("battery_power_use_pct", "Battery Power Use (%)"),
    ("battery_cycle", "Battery Cycle"),
    ("soc_min_pct", "Battery SoC Min (%)"),
    ("soc_max_pct", "Battery SoC Max (%)"),
    ("soc_last_pct", "Battery SoC Last (%)"),
    ("charge_efficiency_pct", "Charge Efficiency (%)"),
    ("discharge_efficiency_pct", "Discharge Efficiency (%)"),
)

_NUMERIC_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "sim_power_contract",
        "bu_power_contract",
        "sim_pv_factor",
        "sim_bat_cap",
        "bat_init_cap",
        "sim_bat_lim",
        "bat_limit_rate",
        "sim_bat_power_use",
        "bat_power_use",
        "sim_bat_cycle",
        "bat_cycle",
        "sim_bat_soc_min",
        "bat_soc_min",
        "sim_bat_soc_max",
        "bat_soc_max",
        "sim_bat_soc_last",
        "bat_soc_last",
        "sim_bat_ch_eff",
        "bat_eff_ch",
        "sim_bat_disch_eff",
        "bat_eff_dis",
    }
)

# (min_value, max_value, strict_min)
_NUMERIC_FIELD_BOUNDS: dict[str, tuple[float, float | None, bool]] = {
    "power_contract_kw": (0.0, None, False),
    "pv_factor": (0.0, None, False),
    "battery_capacity_kwh": (0.0, None, False),
    "battery_limit_kw": (0.0, None, False),
    "battery_power_use_pct": (0.0, 100.0, False),
    "battery_cycle": (0.0, None, False),
    "soc_min_pct": (0.0, 100.0, False),
    "soc_max_pct": (0.0, 100.0, False),
    "soc_last_pct": (0.0, 100.0, False),
    "charge_efficiency_pct": (0.0, 100.0, True),
    "discharge_efficiency_pct": (0.0, 100.0, True),
}

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _stringify(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(
            f"Non-finite float value is not allowed in TROEF capture: {value!r}"
        )
    return str(value)


def _lookup(source: CaptureDict, key: str) -> tuple[str, bool]:
    if key in source:
        raw = source[key]
        if key in _NUMERIC_SOURCE_KEYS and isinstance(raw, bool):
            raise ValueError(
                f"Boolean value is not allowed for numeric TROEF field '{key}'"
            )
        return _stringify(raw), True
    return "", False


def _validate_mapping(value: object, name: str) -> CaptureDict:
    if not isinstance(value, Mapping):
        raise TypeError(f"'{name}' must be a mapping, got {type(value).__name__}")
    return value


def _extract_section(parent: CaptureDict, key: str) -> CaptureDict:
    section = parent.get(key)
    if section is None:
        return {}
    return _validate_mapping(section, f"building_response['{key}']")


def _validate_capture_file_path(raw_path: str, field_name: str) -> str:
    if not raw_path:
        return ""
    if "\x00" in raw_path or "\n" in raw_path or "\r" in raw_path:
        raise ValueError(f"'{field_name}' contains forbidden control characters")
    stripped = raw_path.strip()
    if (
        stripped.startswith(("/", "\\"))
        or _WINDOWS_DRIVE_RE.match(stripped) is not None
    ):
        raise ValueError(f"'{field_name}' must be a relative path, got {raw_path!r}")
    segments = [seg for seg in re.split(r"[/\\]+", stripped) if seg]
    if ".." in segments:
        raise ValueError(
            f"Path traversal ('..') is not allowed in '{field_name}': {raw_path!r}"
        )
    return raw_path


def _parse_bounded_float(
    raw: str,
    field: str,
    *,
    min_value: float,
    max_value: float | None,
    strict_min: bool,
) -> float:
    try:
        parsed = float(raw.strip())
    except ValueError as exc:
        raise ValueError(
            f"TROEF capture field '{field}' must be numeric, got {raw!r}"
        ) from exc
    if not math.isfinite(parsed):
        raise ValueError(f"TROEF capture field '{field}' must be finite, got {raw!r}")
    if strict_min and parsed <= min_value:
        raise ValueError(
            f"TROEF capture field '{field}' must be > {min_value}, got {parsed}"
        )
    if not strict_min and parsed < min_value:
        raise ValueError(
            f"TROEF capture field '{field}' must be >= {min_value}, got {parsed}"
        )
    if max_value is not None and parsed > max_value:
        raise ValueError(
            f"TROEF capture field '{field}' must be <= {max_value}, got {parsed}"
        )
    return parsed


def _validate_resolved_numeric_fields(resolved: Mapping[str, str]) -> None:
    parsed_values: dict[str, float] = {}
    for field, (min_val, max_val, strict_min) in _NUMERIC_FIELD_BOUNDS.items():
        raw = resolved.get(field, "")
        if not raw.strip():
            continue
        parsed_values[field] = _parse_bounded_float(
            raw,
            field,
            min_value=min_val,
            max_value=max_val,
            strict_min=strict_min,
        )

    soc_min = parsed_values.get("soc_min_pct")
    soc_max = parsed_values.get("soc_max_pct")
    soc_last = parsed_values.get("soc_last_pct")
    if soc_min is not None and soc_max is not None and soc_min > soc_max:
        raise ValueError(
            f"soc_min_pct ({soc_min}) must not exceed soc_max_pct ({soc_max})"
        )
    if soc_last is not None:
        if soc_min is not None and soc_last < soc_min:
            raise ValueError(
                f"soc_last_pct ({soc_last}) must not be below soc_min_pct ({soc_min})"
            )
        if soc_max is not None and soc_last > soc_max:
            raise ValueError(
                f"soc_last_pct ({soc_last}) must not exceed soc_max_pct ({soc_max})"
            )


def normalize_retrofit_label(value: str | None) -> str:
    text = (value or "").strip().strip("[]").strip("'\"")
    lowered = text.lower()
    mapping = {
        "basecase": "Basecase",
        "basic": "Basic",
        "intermediate": "Intermediate",
        "advanced": "Advanced",
        "custom": "Custom",
    }
    return mapping.get(lowered, text)


def parse_runtime_log(log_text: str) -> dict[str, Any]:
    if not isinstance(log_text, str):
        raise TypeError(f"log_text must be a string, got {type(log_text).__name__}")
    missing_files = sorted(
        {
            match.group(1)
            for match in re.finditer(
                r"([A-Z]:\\[^\r\n]+?) does not exist\. Using default file\.",
                log_text,
            )
        }
    )
    mid_values = [
        int(match.group(1)) for match in re.finditer(r"mid:\s*(\d+)", log_text)
    ]
    runtime: dict[str, Any] = {
        "missing_files": missing_files,
        "used_default_inputs": bool(missing_files),
        "date_parse_warning_count": len(
            re.findall(r"Warning: Failed to parse date value", log_text)
        ),
        "mid_count": len(mid_values),
        "mid_max": max(mid_values) if mid_values else None,
    }
    for label, pattern in (
        ("Is Thermal", r"Is Thermal\??"),
        ("Retrofit Package", r"Retrofit Package"),
        ("Retrofit Params", r"Retrofit Params"),
        ("Model to Simulate", r"Model to Simulate"),
        ("Building Name", r"Building Name"),
        ("Group Buildings", r"Group Buildings"),
        ("Weather Address", r"Weather Address"),
    ):
        match = re.search(rf"{pattern}[ \t]*:[ \t]*([^\r\n]+)", log_text)
        if match:
            runtime[label] = match.group(1).strip()
    return runtime


def _resolve_field(
    runtime: dict[str, Any],
    simulation_row: CaptureDict,
    simulation_data: CaptureDict,
    building: CaptureDict,
    battery: CaptureDict,
    field: str,
) -> str:
    if field == "building_name":
        return _pick_present(
            (_lookup(runtime, "Building Name"), False),
            (_lookup(simulation_data, "bu_name"), False),
            (_lookup(building, "bu_name"), False),
        )
    if field == "group_buildings":
        return _pick_present(
            (_lookup(runtime, "Group Buildings"), False),
            (_lookup(simulation_data, "bu_group_building_name"), False),
            (_lookup(building, "bu_group_building_name"), False),
        )
    if field == "weather_address":
        return _pick_present(
            (_lookup(runtime, "Weather Address"), False),
            (_lookup(simulation_data, "bu_weather_address"), False),
            (_lookup(building, "bu_weather_address"), False),
        )
    if field == "is_thermal":
        return _pick_present(
            (_lookup(runtime, "Is Thermal"), False),
            (_lookup(simulation_row, "sim_is_thermal"), False),
            (_lookup(simulation_data, "bu_is_thermal"), False),
            (_lookup(building, "bu_is_thermal"), False),
        )
    if field == "model_to_simulation":
        return _pick_present(
            (_lookup(runtime, "Model to Simulate"), False),
            (_lookup(simulation_row, "sim_model_to_simulation"), False),
            (_lookup(simulation_data, "bu_model_to_simulation"), False),
            (_lookup(building, "bu_model_to_simulation"), False),
        )
    if field == "retrofit_package":
        resolved = _pick_present(
            (
                (
                    _lookup(runtime, "Retrofit Package")[0],
                    "Retrofit Package" in runtime,
                ),
                True,
            ),
            (_lookup(simulation_row, "sim_retrofit_select"), True),
            (_lookup(simulation_data, "bu_retrofit_select"), False),
            (_lookup(building, "bu_retrofit_select"), False),
        )
        return normalize_retrofit_label(resolved)
    if field == "retrofit_params":
        return _pick_present(
            (
                (_lookup(runtime, "Retrofit Params")[0], "Retrofit Params" in runtime),
                True,
            ),
            (_lookup(simulation_row, "sim_retrofit_params"), True),
            (_lookup(simulation_data, "bu_retrofit_params"), False),
            (_lookup(building, "bu_retrofit_params"), False),
        )
    if field == "power_contract_kw":
        return _pick_present(
            (_lookup(simulation_row, "sim_power_contract"), True),
            (_lookup(simulation_data, "bu_power_contract"), False),
            (_lookup(building, "bu_power_contract"), False),
        )
    if field == "pv_factor":
        return _pick_present((_lookup(simulation_row, "sim_pv_factor"), True))
    if field == "battery_capacity_kwh":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_cap"), True),
            (_lookup(simulation_data, "bat_init_cap"), False),
            (_lookup(battery, "bat_init_cap"), False),
        )
    if field == "battery_limit_kw":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_lim"), True),
            (_lookup(simulation_data, "bat_limit_rate"), False),
            (_lookup(battery, "bat_limit_rate"), False),
        )
    if field == "battery_power_use_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_power_use"), True),
            (_lookup(simulation_data, "bat_power_use"), False),
            (_lookup(battery, "bat_power_use"), False),
        )
    if field == "battery_cycle":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_cycle"), True),
            (_lookup(simulation_data, "bat_cycle"), False),
            (_lookup(battery, "bat_cycle"), False),
        )
    if field == "soc_min_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_soc_min"), True),
            (_lookup(simulation_data, "bat_soc_min"), False),
            (_lookup(battery, "bat_soc_min"), False),
        )
    if field == "soc_max_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_soc_max"), True),
            (_lookup(simulation_data, "bat_soc_max"), False),
            (_lookup(battery, "bat_soc_max"), False),
        )
    if field == "soc_last_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_soc_last"), True),
            (_lookup(simulation_data, "bat_soc_last"), False),
            (_lookup(battery, "bat_soc_last"), False),
        )
    if field == "charge_efficiency_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_ch_eff"), True),
            (_lookup(simulation_data, "bat_eff_ch"), False),
            (_lookup(battery, "bat_eff_ch"), False),
        )
    if field == "discharge_efficiency_pct":
        return _pick_present(
            (_lookup(simulation_row, "sim_bat_disch_eff"), True),
            (_lookup(simulation_data, "bat_eff_dis"), False),
            (_lookup(battery, "bat_eff_dis"), False),
        )
    raise KeyError(field)


def _pick_present(*candidates: tuple[tuple[str, bool], bool]) -> str:
    for (value, present), allow_empty in candidates:
        if present and (allow_empty or value != ""):
            return value
    return ""


def build_capture_summary(
    building_response: CaptureDict,
    simulation_row: CaptureDict,
    simulation_data: CaptureDict,
    runtime_log: str,
) -> dict[str, Any]:
    building_response = _validate_mapping(building_response, "building_response")
    simulation_row = _validate_mapping(simulation_row, "simulation_row")
    simulation_data = _validate_mapping(simulation_data, "simulation_data")

    building = _extract_section(building_response, "building")
    battery = _extract_section(building_response, "battery")
    pv = _extract_section(building_response, "pv")
    runtime = parse_runtime_log(runtime_log)

    resolved: dict[str, str] = {
        "simulation_id": _stringify(simulation_row.get("sim_id")),
        "configured_demand_file": _validate_capture_file_path(
            _stringify(building.get("bu_demand_file")), "bu_demand_file"
        ),
        "configured_pv_file": _validate_capture_file_path(
            _stringify(pv.get("pv_file")), "pv_file"
        ),
        "configured_param_file": _validate_capture_file_path(
            _stringify(building.get("bu_building_param_file")),
            "bu_building_param_file",
        ),
    }
    for field, _label in TRACKED_FIELDS:
        resolved[field] = _resolve_field(
            runtime, simulation_row, simulation_data, building, battery, field
        )

    _validate_resolved_numeric_fields(resolved)

    source_rows = [
        {
            "source": "building_response",
            **_capture_row_from_building(building, battery, pv),
        },
        {
            "source": "selected_simulation",
            **_capture_row_from_simulation(simulation_row),
        },
        {
            "source": "simulation_data",
            **_capture_row_from_simulation_data(simulation_data),
        },
        {
            "source": "runtime_log",
            **_capture_row_from_runtime(runtime),
        },
        {
            "source": "resolved",
            **{field: resolved[field] for field, _label in TRACKED_FIELDS},
        },
    ]

    observations: list[str] = []
    if runtime["used_default_inputs"]:
        observations.append(
            "TROEF configured building-specific demand/PV files in the UI, "
            "but the runtime log shows those files were missing and TROEF "
            "fell back to defaults."
        )
    if runtime["date_parse_warning_count"]:
        observations.append(
            "The runtime log contains date parsing warnings, which suggests "
            "TROEF saw stringified timestamp arrays or trailing NaN values in "
            "at least one input path."
        )
    if (
        normalize_retrofit_label(_stringify(building.get("bu_retrofit_select")))
        != resolved["retrofit_package"]
    ):
        observations.append(
            "The building response default retrofit package does not match "
            "the executed simulation/runtime package."
        )
    if _stringify(simulation_data.get("bu_retrofit_select")) != _stringify(
        simulation_row.get("sim_retrofit_select")
    ):
        observations.append(
            "The `simulation data` payload disagrees with the selected "
            "simulation row, so it should be treated as editable form state "
            "rather than the executed run configuration."
        )

    return {
        "resolved": resolved,
        "runtime": runtime,
        "source_rows": source_rows,
        "observations": observations,
    }


def _capture_row_from_building(
    building: CaptureDict, battery: CaptureDict, pv: CaptureDict
) -> dict[str, str]:
    return {
        "building_name": _stringify(building.get("bu_name")),
        "group_buildings": _stringify(building.get("bu_group_building_name")),
        "weather_address": _stringify(building.get("bu_weather_address")),
        "is_thermal": _stringify(building.get("bu_is_thermal")),
        "model_to_simulation": _stringify(building.get("bu_model_to_simulation")),
        "retrofit_package": normalize_retrofit_label(
            _stringify(building.get("bu_retrofit_select"))
        ),
        "retrofit_params": _stringify(building.get("bu_retrofit_params")),
        "power_contract_kw": _stringify(building.get("bu_power_contract")),
        "pv_factor": "1.00" if _stringify(pv.get("pv_id")) else "",
        "battery_capacity_kwh": _stringify(battery.get("bat_init_cap")),
        "battery_limit_kw": _stringify(battery.get("bat_limit_rate")),
        "battery_power_use_pct": _stringify(battery.get("bat_power_use")),
        "battery_cycle": _stringify(battery.get("bat_cycle")),
        "soc_min_pct": _stringify(battery.get("bat_soc_min")),
        "soc_max_pct": _stringify(battery.get("bat_soc_max")),
        "soc_last_pct": _stringify(battery.get("bat_soc_last")),
        "charge_efficiency_pct": _stringify(battery.get("bat_eff_ch")),
        "discharge_efficiency_pct": _stringify(battery.get("bat_eff_dis")),
    }


def _capture_row_from_simulation(simulation_row: CaptureDict) -> dict[str, str]:
    return {
        "building_name": "",
        "group_buildings": "",
        "weather_address": "",
        "is_thermal": _stringify(simulation_row.get("sim_is_thermal")),
        "model_to_simulation": _stringify(
            simulation_row.get("sim_model_to_simulation")
        ),
        "retrofit_package": normalize_retrofit_label(
            _stringify(simulation_row.get("sim_retrofit_select"))
        ),
        "retrofit_params": _stringify(simulation_row.get("sim_retrofit_params")),
        "power_contract_kw": _stringify(simulation_row.get("sim_power_contract")),
        "pv_factor": _stringify(simulation_row.get("sim_pv_factor")),
        "battery_capacity_kwh": _stringify(simulation_row.get("sim_bat_cap")),
        "battery_limit_kw": _stringify(simulation_row.get("sim_bat_lim")),
        "battery_power_use_pct": _stringify(simulation_row.get("sim_bat_power_use")),
        "battery_cycle": _stringify(simulation_row.get("sim_bat_cycle")),
        "soc_min_pct": _stringify(simulation_row.get("sim_bat_soc_min")),
        "soc_max_pct": _stringify(simulation_row.get("sim_bat_soc_max")),
        "soc_last_pct": _stringify(simulation_row.get("sim_bat_soc_last")),
        "charge_efficiency_pct": _stringify(simulation_row.get("sim_bat_ch_eff")),
        "discharge_efficiency_pct": _stringify(simulation_row.get("sim_bat_disch_eff")),
    }


def _capture_row_from_simulation_data(simulation_data: CaptureDict) -> dict[str, str]:
    return {
        "building_name": _stringify(simulation_data.get("bu_name")),
        "group_buildings": _stringify(simulation_data.get("bu_group_building_name")),
        "weather_address": _stringify(simulation_data.get("bu_weather_address")),
        "is_thermal": _stringify(simulation_data.get("bu_is_thermal")),
        "model_to_simulation": _stringify(
            simulation_data.get("bu_model_to_simulation")
        ),
        "retrofit_package": normalize_retrofit_label(
            _stringify(simulation_data.get("bu_retrofit_select"))
        ),
        "retrofit_params": _stringify(simulation_data.get("bu_retrofit_params")),
        "power_contract_kw": _stringify(simulation_data.get("bu_power_contract")),
        "pv_factor": "",
        "battery_capacity_kwh": _stringify(simulation_data.get("bat_init_cap")),
        "battery_limit_kw": _stringify(simulation_data.get("bat_limit_rate")),
        "battery_power_use_pct": _stringify(simulation_data.get("bat_power_use")),
        "battery_cycle": _stringify(simulation_data.get("bat_cycle")),
        "soc_min_pct": _stringify(simulation_data.get("bat_soc_min")),
        "soc_max_pct": _stringify(simulation_data.get("bat_soc_max")),
        "soc_last_pct": _stringify(simulation_data.get("bat_soc_last")),
        "charge_efficiency_pct": _stringify(simulation_data.get("bat_eff_ch")),
        "discharge_efficiency_pct": _stringify(simulation_data.get("bat_eff_dis")),
    }


def _capture_row_from_runtime(runtime: dict[str, Any]) -> dict[str, str]:
    return {
        "building_name": _stringify(runtime.get("Building Name")),
        "group_buildings": _stringify(runtime.get("Group Buildings")),
        "weather_address": _stringify(runtime.get("Weather Address")),
        "is_thermal": _stringify(runtime.get("Is Thermal")),
        "model_to_simulation": _stringify(runtime.get("Model to Simulate")),
        "retrofit_package": normalize_retrofit_label(
            _stringify(runtime.get("Retrofit Package"))
        ),
        "retrofit_params": _stringify(runtime.get("Retrofit Params")),
        "power_contract_kw": "",
        "pv_factor": "",
        "battery_capacity_kwh": "",
        "battery_limit_kw": "",
        "battery_power_use_pct": "",
        "battery_cycle": "",
        "soc_min_pct": "",
        "soc_max_pct": "",
        "soc_last_pct": "",
        "charge_efficiency_pct": "",
        "discharge_efficiency_pct": "",
    }
