"""ATES / Dutch WKO (BRL 6000-21 / NEN-EN 15450) seasonal aquifer thermal storage engine.

Pure calculation module (stdlib-only, zero DB/I/O, deterministic dict in / dict out).
Models a warm-well / cold-well Aquifer Thermal Energy Storage (ATES) doublet coupled
to a water-to-water heat pump, direct passive/free cooling, auxiliary backup units,
hydraulic well pumping, simultaneous building-side heat recovery, statutory WKO
aquifer thermal imbalance compliance (BRL 6000-21), least-cost active thermal
regeneration, and an air-source heat pump + mechanical chiller baseline comparison.

All multi-step accumulations use ``math.fsum`` for zero-drift energy and groundwater
volume conservation across 8,760-hour and 35,040-step (15-min) horizons up to 50 MW_th
campus scale.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical & default constants
# ---------------------------------------------------------------------------

_KELVIN_OFFSET: float = 273.15
_STANDARD_GRAVITY_M_S2: float = 9.80665
_SECONDS_PER_HOUR: float = 3600.0

_DEFAULT_STEP_HOURS: float = 1.0
_DEFAULT_T_WARM_C: float = 16.0
_DEFAULT_T_COLD_C: float = 8.0
_DEFAULT_HX_DELTA_T_C: float = 2.0
_DEFAULT_RHO_WATER_KG_M3: float = 1000.0
_DEFAULT_CP_WATER_KJ_KG_K: float = 4.186
_DEFAULT_ETA_RECOVERY: float = 0.85
_DEFAULT_MAX_WELL_FLOW_M3_PER_H: float = 100.0
_DEFAULT_WELL_PUMP_HEAD_M: float = 30.0
_DEFAULT_ETA_WELL_PUMP: float = 0.70

_DEFAULT_HP_MAX_TH_KW: float = 500.0
_DEFAULT_T_HEATING_SUPPLY_C: float = 45.0
_DEFAULT_HP_ETA_CARNOT: float = 0.50
_DEFAULT_HP_COP_MIN: float = 1.5
_DEFAULT_HP_COP_MAX: float = 7.0

_DEFAULT_FREE_COOLING_MAX_TH_KW: float = 500.0
_DEFAULT_FREE_COOLING_CIRC_SPECIFIC_ELEC: float = 0.01

_DEFAULT_AUX_HEAT_ETA: float = 1.0
_DEFAULT_AUX_HEAT_MODE: str = "electric"
_DEFAULT_GAS_PRICE_EUR_PER_KWH: float = 0.10
_DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH: float = 0.202
_DEFAULT_AUX_CHILLER_EER: float = 3.5

_DEFAULT_MAX_IMBALANCE_RATIO: float = 0.15
_DEFAULT_REGENERATION_ENABLED: bool = True
_DEFAULT_REGEN_MAX_TH_KW: float = 300.0
_DEFAULT_REGEN_SPECIFIC_ELEC: float = 0.05
_DEFAULT_REGEN_MIN_WARM_AMBIENT_C: float = 18.0
_DEFAULT_REGEN_MAX_COLD_AMBIENT_C: float = 6.0

_DEFAULT_IMPORT_PRICE_EUR_PER_KWH: float = 0.25
_DEFAULT_EXPORT_PRICE_EUR_PER_KWH: float = 0.07
_DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH: float = 0.389  # NL grid average

_DEFAULT_BASELINE_ASHP_ETA_CARNOT: float = 0.45
_DEFAULT_BASELINE_ASHP_HX_DELTA_T_C: float = 5.0
_DEFAULT_BASELINE_ASHP_COP_MIN: float = 1.5
_DEFAULT_BASELINE_ASHP_COP_MAX: float = 5.5

_VALID_AUX_HEAT_MODES: frozenset[str] = frozenset({"electric", "gas"})


# ---------------------------------------------------------------------------
# Tolerance & validation helpers
# ---------------------------------------------------------------------------


def _tolerance(scale: float) -> float:
    """Return magnitude-scaled numerical tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _as_finite_float(value: Any, name: str) -> float:
    """Validate and convert a scalar numeric value, rejecting bool/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _as_bool(value: Any, name: str) -> bool:
    """Validate strict boolean parameter."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _as_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = False,
) -> list[float]:
    """Validate a non-empty numeric sequence of finite floats."""
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise ValueError(
            f"{name} must be a sequence of finite numbers, got {type(value).__name__}"
        )
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(
            f"{name} length ({n}) does not match expected ({expected_len})"
        )
    out: list[float] = [0.0] * n
    for idx, item in enumerate(value):
        v = _as_finite_float(item, f"{name}[{idx}]")
        if not allow_negative and v < 0.0:
            raise ValueError(f"{name}[{idx}] must be >= 0.0, got {v}")
        out[idx] = v
    return out


def _as_scalar_or_series(
    value: Any,
    name: str,
    n_steps: int,
    *,
    allow_negative: bool = False,
) -> list[float]:
    """Expand a scalar float or validate a length-n sequence of floats."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a float or sequence of floats, got bool")
    if isinstance(value, (int, float)):
        v = _as_finite_float(value, name)
        if not allow_negative and v < 0.0:
            raise ValueError(f"{name} must be >= 0.0, got {v}")
        return [v] * n_steps
    return _as_float_series(
        value, name, expected_len=n_steps, allow_negative=allow_negative
    )


# ---------------------------------------------------------------------------
# Pure physics helper functions
# ---------------------------------------------------------------------------


def groundwater_thermal_capacity_kw_per_m3h(
    rho_water_kg_m3: float = _DEFAULT_RHO_WATER_KG_M3,
    cp_water_kj_kg_k: float = _DEFAULT_CP_WATER_KJ_KG_K,
) -> float:
    """Return volumetric thermal capacity of water in kW / ((m^3/h) * K).

    Equals ``rho_water_kg_m3 * cp_water_kj_kg_k / 3600.0`` (also kWh / (m^3 * K)).
    """
    rho = _as_finite_float(rho_water_kg_m3, "rho_water_kg_m3")
    cp = _as_finite_float(cp_water_kj_kg_k, "cp_water_kj_kg_k")
    if rho <= 0.0:
        raise ValueError(f"rho_water_kg_m3 must be > 0.0, got {rho}")
    if cp <= 0.0:
        raise ValueError(f"cp_water_kj_kg_k must be > 0.0, got {cp}")
    return (rho * cp) / _SECONDS_PER_HOUR


def thermal_power_from_flow_kw(
    flow_m3_per_h: float,
    delta_t_k: float,
    rho_water_kg_m3: float = _DEFAULT_RHO_WATER_KG_M3,
    cp_water_kj_kg_k: float = _DEFAULT_CP_WATER_KJ_KG_K,
) -> float:
    """Compute thermal power [kW_th] from groundwater flow [m^3/h] and delta-T [K]."""
    flow = _as_finite_float(flow_m3_per_h, "flow_m3_per_h")
    dt_k = _as_finite_float(delta_t_k, "delta_t_k")
    if flow < 0.0:
        raise ValueError(f"flow_m3_per_h must be >= 0.0, got {flow}")
    if dt_k <= 0.0:
        raise ValueError(f"delta_t_k must be > 0.0, got {dt_k}")
    c_vol = groundwater_thermal_capacity_kw_per_m3h(rho_water_kg_m3, cp_water_kj_kg_k)
    return flow * c_vol * dt_k


def flow_from_thermal_power_m3_per_h(
    thermal_kw: float,
    delta_t_k: float,
    rho_water_kg_m3: float = _DEFAULT_RHO_WATER_KG_M3,
    cp_water_kj_kg_k: float = _DEFAULT_CP_WATER_KJ_KG_K,
) -> float:
    """Compute required groundwater flow [m^3/h] for thermal power [kW_th] and delta-T [K]."""
    q_th = _as_finite_float(thermal_kw, "thermal_kw")
    dt_k = _as_finite_float(delta_t_k, "delta_t_k")
    if q_th < 0.0:
        raise ValueError(f"thermal_kw must be >= 0.0, got {q_th}")
    if dt_k <= 0.0:
        raise ValueError(f"delta_t_k must be > 0.0, got {dt_k}")
    c_vol = groundwater_thermal_capacity_kw_per_m3h(rho_water_kg_m3, cp_water_kj_kg_k)
    return q_th / (c_vol * dt_k)


def well_pumping_power_kw(
    flow_m3_per_h: float,
    well_pump_head_m: float = _DEFAULT_WELL_PUMP_HEAD_M,
    eta_well_pump: float = _DEFAULT_ETA_WELL_PUMP,
    rho_water_kg_m3: float = _DEFAULT_RHO_WATER_KG_M3,
) -> float:
    """Compute submersible well pump electrical power [kW_e].

    Uses ``P = rho * g * (flow / 3600) * H / (eta_well_pump * 1000)``.
    """
    flow = _as_finite_float(flow_m3_per_h, "flow_m3_per_h")
    head = _as_finite_float(well_pump_head_m, "well_pump_head_m")
    eta = _as_finite_float(eta_well_pump, "eta_well_pump")
    rho = _as_finite_float(rho_water_kg_m3, "rho_water_kg_m3")
    if flow < 0.0:
        raise ValueError(f"flow_m3_per_h must be >= 0.0, got {flow}")
    if head < 0.0:
        raise ValueError(f"well_pump_head_m must be >= 0.0, got {head}")
    if eta <= 0.0 or eta > 1.0:
        raise ValueError(f"eta_well_pump must be in (0.0, 1.0], got {eta}")
    if rho <= 0.0:
        raise ValueError(f"rho_water_kg_m3 must be > 0.0, got {rho}")
    return (
        rho
        * _STANDARD_GRAVITY_M_S2
        * (flow / _SECONDS_PER_HOUR)
        * head
        / (eta * 1000.0)
    )


def carnot_lorentz_cop(
    t_source_c: float,
    t_sink_c: float,
    eta_carnot: float = _DEFAULT_HP_ETA_CARNOT,
    cop_min: float = _DEFAULT_HP_COP_MIN,
    cop_max: float = _DEFAULT_HP_COP_MAX,
) -> float:
    """Compute bounded Carnot-Lorentz heating COP from source to sink temperature [degC]."""
    t_src = _as_finite_float(t_source_c, "t_source_c")
    t_snk = _as_finite_float(t_sink_c, "t_sink_c")
    eta = _as_finite_float(eta_carnot, "eta_carnot")
    c_min = _as_finite_float(cop_min, "cop_min")
    c_max = _as_finite_float(cop_max, "cop_max")

    t_src_k = t_src + _KELVIN_OFFSET
    t_snk_k = t_snk + _KELVIN_OFFSET
    if t_src_k <= 0.0:
        raise ValueError(f"t_source_c ({t_src}) must be above absolute zero")
    if t_snk_k <= 0.0:
        raise ValueError(f"t_sink_c ({t_snk}) must be above absolute zero")
    if eta <= 0.0 or eta > 1.0:
        raise ValueError(f"eta_carnot must be in (0.0, 1.0], got {eta}")
    if c_min < 1.0:
        raise ValueError(f"cop_min must be >= 1.0, got {c_min}")
    if c_max < c_min:
        raise ValueError(f"cop_max ({c_max}) must be >= cop_min ({c_min})")

    if t_snk_k <= t_src_k:
        return c_max
    cop_raw = eta * (t_snk_k / (t_snk_k - t_src_k))
    if cop_raw < c_min:
        return c_min
    if cop_raw > c_max:
        return c_max
    return cop_raw


def aquifer_imbalance_ratio(
    q_ext_warm_kwh_th: float,
    q_inj_warm_kwh_th: float,
) -> float:
    """Compute statutory WKO aquifer imbalance ratio in [-1.0, 1.0].

    Defined as ``(q_ext_warm - q_inj_warm) / max(q_ext_warm, q_inj_warm)``,
    returning ``0.0`` when both extraction and injection are ``0.0``.
    Positive values indicate net heat extraction (cooling aquifer); negative
    values indicate net heat injection (warming aquifer).
    """
    q_ext = _as_finite_float(q_ext_warm_kwh_th, "q_ext_warm_kwh_th")
    q_inj = _as_finite_float(q_inj_warm_kwh_th, "q_inj_warm_kwh_th")
    if q_ext < 0.0:
        raise ValueError(f"q_ext_warm_kwh_th must be >= 0.0, got {q_ext}")
    if q_inj < 0.0:
        raise ValueError(f"q_inj_warm_kwh_th must be >= 0.0, got {q_inj}")
    denom = max(q_ext, q_inj)
    if denom == 0.0:
        return 0.0
    return (q_ext - q_inj) / denom


# ---------------------------------------------------------------------------
# Validated internal configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _AtesConfig:
    n_steps: int
    step_hours: float
    heating_demand_kw: list[float]
    cooling_demand_kw: list[float]
    ambient_temp_c: list[float]
    pv_kw: list[float]
    import_price: list[float]
    export_price: list[float]
    grid_ef: list[float]
    t_warm_c: float
    t_cold_c: float
    hx_delta_t_c: float
    rho_water_kg_m3: float
    cp_water_kj_kg_k: float
    eta_recovery: float
    max_well_flow_m3_per_h: float
    well_pump_head_m: float
    eta_well_pump: float
    hp_max_th_kw: float
    t_heating_supply_c: float
    hp_eta_carnot: float
    hp_cop_min: float
    hp_cop_max: float
    free_cooling_max_th_kw: float
    free_cooling_circ_specific_elec: float
    aux_heat_eta: float
    aux_heat_mode: str
    gas_price_eur_per_kwh: float
    gas_ef_kg_per_kwh: float
    aux_chiller_eer: float
    grid_export_limit_kw: float | None
    max_imbalance_ratio: float
    regeneration_enabled: bool
    regen_max_th_kw: float
    regen_specific_elec: float
    regen_min_warm_ambient_c: float
    regen_max_cold_ambient_c: float
    baseline_ashp_max_th_kw: float
    baseline_ashp_eta_carnot: float
    baseline_ashp_hx_delta_t_c: float
    baseline_ashp_cop_min: float
    baseline_ashp_cop_max: float
    baseline_chiller_eer: float
    include_timeseries: bool


def _parse_config(params: Mapping[str, Any]) -> _AtesConfig:
    if not isinstance(params, Mapping):
        raise ValueError(f"params must be a mapping, got {type(params).__name__}")

    for req_key in ("heating_demand_kw", "cooling_demand_kw", "ambient_temp_c"):
        if req_key not in params:
            raise ValueError(f"Missing required parameter: {req_key}")

    heating = _as_float_series(params["heating_demand_kw"], "heating_demand_kw")
    n_steps = len(heating)
    cooling = _as_float_series(
        params["cooling_demand_kw"], "cooling_demand_kw", expected_len=n_steps
    )
    ambient = _as_float_series(
        params["ambient_temp_c"],
        "ambient_temp_c",
        expected_len=n_steps,
        allow_negative=True,
    )

    step_hours = _as_finite_float(
        params.get("step_hours", _DEFAULT_STEP_HOURS), "step_hours"
    )
    if step_hours <= 0.0:
        raise ValueError(f"step_hours must be > 0.0, got {step_hours}")

    pv_kw = _as_scalar_or_series(params.get("pv_kw", 0.0), "pv_kw", n_steps)
    import_price = _as_scalar_or_series(
        params.get(
            "electricity_import_price_eur_per_kwh", _DEFAULT_IMPORT_PRICE_EUR_PER_KWH
        ),
        "electricity_import_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    export_price = _as_scalar_or_series(
        params.get(
            "electricity_export_price_eur_per_kwh", _DEFAULT_EXPORT_PRICE_EUR_PER_KWH
        ),
        "electricity_export_price_eur_per_kwh",
        n_steps,
        allow_negative=True,
    )
    grid_ef = _as_scalar_or_series(
        params.get(
            "grid_emission_factor_kg_per_kwh",
            _DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH,
        ),
        "grid_emission_factor_kg_per_kwh",
        n_steps,
    )

    t_warm_c = _as_finite_float(params.get("t_warm_c", _DEFAULT_T_WARM_C), "t_warm_c")
    t_cold_c = _as_finite_float(params.get("t_cold_c", _DEFAULT_T_COLD_C), "t_cold_c")
    if t_cold_c + _KELVIN_OFFSET <= 0.0:
        raise ValueError(f"t_cold_c ({t_cold_c}) must be above absolute zero")
    if t_warm_c <= t_cold_c:
        raise ValueError(
            f"t_warm_c ({t_warm_c}) must be strictly greater than t_cold_c ({t_cold_c})"
        )

    hx_delta_t_c = _as_finite_float(
        params.get("hx_delta_t_c", _DEFAULT_HX_DELTA_T_C), "hx_delta_t_c"
    )
    if hx_delta_t_c < 0.0:
        raise ValueError(f"hx_delta_t_c must be >= 0.0, got {hx_delta_t_c}")
    if (t_warm_c - hx_delta_t_c) + _KELVIN_OFFSET <= 0.0:
        raise ValueError("t_warm_c - hx_delta_t_c must be above absolute zero")

    rho_water = _as_finite_float(
        params.get("rho_water_kg_m3", _DEFAULT_RHO_WATER_KG_M3), "rho_water_kg_m3"
    )
    cp_water = _as_finite_float(
        params.get("cp_water_kj_kg_k", _DEFAULT_CP_WATER_KJ_KG_K), "cp_water_kj_kg_k"
    )
    if rho_water <= 0.0:
        raise ValueError(f"rho_water_kg_m3 must be > 0.0, got {rho_water}")
    if cp_water <= 0.0:
        raise ValueError(f"cp_water_kj_kg_k must be > 0.0, got {cp_water}")

    eta_recovery = _as_finite_float(
        params.get("eta_recovery", _DEFAULT_ETA_RECOVERY), "eta_recovery"
    )
    if eta_recovery <= 0.0 or eta_recovery > 1.0:
        raise ValueError(f"eta_recovery must be in (0.0, 1.0], got {eta_recovery}")

    max_well_flow = _as_finite_float(
        params.get("max_well_flow_m3_per_h", _DEFAULT_MAX_WELL_FLOW_M3_PER_H),
        "max_well_flow_m3_per_h",
    )
    if max_well_flow < 0.0:
        raise ValueError(f"max_well_flow_m3_per_h must be >= 0.0, got {max_well_flow}")

    well_pump_head = _as_finite_float(
        params.get("well_pump_head_m", _DEFAULT_WELL_PUMP_HEAD_M), "well_pump_head_m"
    )
    if well_pump_head < 0.0:
        raise ValueError(f"well_pump_head_m must be >= 0.0, got {well_pump_head}")

    eta_well_pump = _as_finite_float(
        params.get("eta_well_pump", _DEFAULT_ETA_WELL_PUMP), "eta_well_pump"
    )
    if eta_well_pump <= 0.0 or eta_well_pump > 1.0:
        raise ValueError(f"eta_well_pump must be in (0.0, 1.0], got {eta_well_pump}")

    hp_max_th_kw = _as_finite_float(
        params.get("hp_max_th_kw", _DEFAULT_HP_MAX_TH_KW), "hp_max_th_kw"
    )
    if hp_max_th_kw < 0.0:
        raise ValueError(f"hp_max_th_kw must be >= 0.0, got {hp_max_th_kw}")

    t_heating_supply_c = _as_finite_float(
        params.get("t_heating_supply_c", _DEFAULT_T_HEATING_SUPPLY_C),
        "t_heating_supply_c",
    )
    if t_heating_supply_c + _KELVIN_OFFSET <= 0.0:
        raise ValueError(
            f"t_heating_supply_c ({t_heating_supply_c}) must be above absolute zero"
        )

    hp_eta_carnot = _as_finite_float(
        params.get("hp_eta_carnot", _DEFAULT_HP_ETA_CARNOT), "hp_eta_carnot"
    )
    hp_cop_min = _as_finite_float(
        params.get("hp_cop_min", _DEFAULT_HP_COP_MIN), "hp_cop_min"
    )
    hp_cop_max = _as_finite_float(
        params.get("hp_cop_max", _DEFAULT_HP_COP_MAX), "hp_cop_max"
    )
    # Validate HP COP bounds immediately
    _ = carnot_lorentz_cop(
        t_warm_c - hx_delta_t_c,
        t_heating_supply_c,
        hp_eta_carnot,
        hp_cop_min,
        hp_cop_max,
    )

    free_cooling_max_th_kw = _as_finite_float(
        params.get("free_cooling_max_th_kw", _DEFAULT_FREE_COOLING_MAX_TH_KW),
        "free_cooling_max_th_kw",
    )
    if free_cooling_max_th_kw < 0.0:
        raise ValueError(
            f"free_cooling_max_th_kw must be >= 0.0, got {free_cooling_max_th_kw}"
        )

    free_cooling_circ_specific_elec = _as_finite_float(
        params.get(
            "free_cooling_circ_specific_elec",
            _DEFAULT_FREE_COOLING_CIRC_SPECIFIC_ELEC,
        ),
        "free_cooling_circ_specific_elec",
    )
    if free_cooling_circ_specific_elec < 0.0:
        raise ValueError(
            "free_cooling_circ_specific_elec must be >= 0.0, "
            f"got {free_cooling_circ_specific_elec}"
        )

    aux_heat_eta = _as_finite_float(
        params.get("aux_heat_eta", _DEFAULT_AUX_HEAT_ETA), "aux_heat_eta"
    )
    if aux_heat_eta <= 0.0 or aux_heat_eta > 1.0:
        raise ValueError(f"aux_heat_eta must be in (0.0, 1.0], got {aux_heat_eta}")

    aux_heat_mode_raw = params.get("aux_heat_mode", _DEFAULT_AUX_HEAT_MODE)
    if (
        not isinstance(aux_heat_mode_raw, str)
        or aux_heat_mode_raw not in _VALID_AUX_HEAT_MODES
    ):
        raise ValueError(
            f"aux_heat_mode must be one of {sorted(_VALID_AUX_HEAT_MODES)}, "
            f"got {aux_heat_mode_raw!r}"
        )

    gas_price = _as_finite_float(
        params.get("gas_price_eur_per_kwh", _DEFAULT_GAS_PRICE_EUR_PER_KWH),
        "gas_price_eur_per_kwh",
    )
    if gas_price < 0.0:
        raise ValueError(f"gas_price_eur_per_kwh must be >= 0.0, got {gas_price}")

    gas_ef = _as_finite_float(
        params.get(
            "gas_emission_factor_kg_per_kwh", _DEFAULT_GAS_EMISSION_FACTOR_KG_PER_KWH
        ),
        "gas_emission_factor_kg_per_kwh",
    )
    if gas_ef < 0.0:
        raise ValueError(f"gas_emission_factor_kg_per_kwh must be >= 0.0, got {gas_ef}")

    aux_chiller_eer = _as_finite_float(
        params.get("aux_chiller_eer", _DEFAULT_AUX_CHILLER_EER), "aux_chiller_eer"
    )
    if aux_chiller_eer <= 0.0:
        raise ValueError(f"aux_chiller_eer must be > 0.0, got {aux_chiller_eer}")

    grid_export_limit_raw = params.get("grid_export_limit_kw", None)
    grid_export_limit_kw: float | None = None
    if grid_export_limit_raw is not None:
        grid_export_limit_kw = _as_finite_float(
            grid_export_limit_raw, "grid_export_limit_kw"
        )
        if grid_export_limit_kw < 0.0:
            raise ValueError(
                f"grid_export_limit_kw must be >= 0.0, got {grid_export_limit_kw}"
            )

    max_imbalance_ratio = _as_finite_float(
        params.get("max_imbalance_ratio", _DEFAULT_MAX_IMBALANCE_RATIO),
        "max_imbalance_ratio",
    )
    if max_imbalance_ratio < 0.0 or max_imbalance_ratio >= 1.0:
        raise ValueError(
            f"max_imbalance_ratio must be in [0.0, 1.0), got {max_imbalance_ratio}"
        )

    regeneration_enabled = _as_bool(
        params.get("regeneration_enabled", _DEFAULT_REGENERATION_ENABLED),
        "regeneration_enabled",
    )
    regen_max_th_kw = _as_finite_float(
        params.get("regen_max_th_kw", _DEFAULT_REGEN_MAX_TH_KW), "regen_max_th_kw"
    )
    if regen_max_th_kw < 0.0:
        raise ValueError(f"regen_max_th_kw must be >= 0.0, got {regen_max_th_kw}")

    regen_specific_elec = _as_finite_float(
        params.get("regen_specific_elec_kw_per_kw_th", _DEFAULT_REGEN_SPECIFIC_ELEC),
        "regen_specific_elec_kw_per_kw_th",
    )
    if regen_specific_elec < 0.0:
        raise ValueError(
            "regen_specific_elec_kw_per_kw_th must be >= 0.0, "
            f"got {regen_specific_elec}"
        )

    regen_min_warm_ambient_c = _as_finite_float(
        params.get("regen_min_warm_ambient_c", _DEFAULT_REGEN_MIN_WARM_AMBIENT_C),
        "regen_min_warm_ambient_c",
    )
    regen_max_cold_ambient_c = _as_finite_float(
        params.get("regen_max_cold_ambient_c", _DEFAULT_REGEN_MAX_COLD_AMBIENT_C),
        "regen_max_cold_ambient_c",
    )
    if regen_min_warm_ambient_c + _KELVIN_OFFSET <= 0.0:
        raise ValueError("regen_min_warm_ambient_c must be above absolute zero")
    if regen_max_cold_ambient_c + _KELVIN_OFFSET <= 0.0:
        raise ValueError("regen_max_cold_ambient_c must be above absolute zero")
    if regen_max_cold_ambient_c > regen_min_warm_ambient_c:
        raise ValueError(
            f"regen_max_cold_ambient_c ({regen_max_cold_ambient_c}) must be <= "
            f"regen_min_warm_ambient_c ({regen_min_warm_ambient_c})"
        )

    baseline_ashp_max_raw = params.get("baseline_ashp_max_th_kw", None)
    if baseline_ashp_max_raw is None:
        baseline_ashp_max_th_kw = hp_max_th_kw
    else:
        baseline_ashp_max_th_kw = _as_finite_float(
            baseline_ashp_max_raw, "baseline_ashp_max_th_kw"
        )
        if baseline_ashp_max_th_kw < 0.0:
            raise ValueError(
                f"baseline_ashp_max_th_kw must be >= 0.0, got {baseline_ashp_max_th_kw}"
            )

    baseline_ashp_eta_carnot = _as_finite_float(
        params.get("baseline_ashp_eta_carnot", _DEFAULT_BASELINE_ASHP_ETA_CARNOT),
        "baseline_ashp_eta_carnot",
    )
    baseline_ashp_hx_delta_t_c = _as_finite_float(
        params.get("baseline_ashp_hx_delta_t_c", _DEFAULT_BASELINE_ASHP_HX_DELTA_T_C),
        "baseline_ashp_hx_delta_t_c",
    )
    if baseline_ashp_hx_delta_t_c < 0.0:
        raise ValueError(
            "baseline_ashp_hx_delta_t_c must be >= 0.0, "
            f"got {baseline_ashp_hx_delta_t_c}"
        )
    baseline_ashp_cop_min = _as_finite_float(
        params.get("baseline_ashp_cop_min", _DEFAULT_BASELINE_ASHP_COP_MIN),
        "baseline_ashp_cop_min",
    )
    baseline_ashp_cop_max = _as_finite_float(
        params.get("baseline_ashp_cop_max", _DEFAULT_BASELINE_ASHP_COP_MAX),
        "baseline_ashp_cop_max",
    )
    if baseline_ashp_eta_carnot <= 0.0 or baseline_ashp_eta_carnot > 1.0:
        raise ValueError(
            f"baseline_ashp_eta_carnot must be in (0.0, 1.0], "
            f"got {baseline_ashp_eta_carnot}"
        )
    if baseline_ashp_cop_min < 1.0:
        raise ValueError(
            f"baseline_ashp_cop_min must be >= 1.0, got {baseline_ashp_cop_min}"
        )
    if baseline_ashp_cop_max < baseline_ashp_cop_min:
        raise ValueError(
            f"baseline_ashp_cop_max ({baseline_ashp_cop_max}) must be >= "
            f"baseline_ashp_cop_min ({baseline_ashp_cop_min})"
        )
    for idx, t_amb in enumerate(ambient):
        if (t_amb - baseline_ashp_hx_delta_t_c) + _KELVIN_OFFSET <= 0.0:
            raise ValueError(
                f"ambient_temp_c[{idx}] - baseline_ashp_hx_delta_t_c must be "
                "above absolute zero"
            )

    baseline_chiller_eer_raw = params.get("baseline_chiller_eer", None)
    if baseline_chiller_eer_raw is None:
        baseline_chiller_eer = aux_chiller_eer
    else:
        baseline_chiller_eer = _as_finite_float(
            baseline_chiller_eer_raw, "baseline_chiller_eer"
        )
        if baseline_chiller_eer <= 0.0:
            raise ValueError(
                f"baseline_chiller_eer must be > 0.0, got {baseline_chiller_eer}"
            )

    include_timeseries = _as_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    return _AtesConfig(
        n_steps=n_steps,
        step_hours=step_hours,
        heating_demand_kw=heating,
        cooling_demand_kw=cooling,
        ambient_temp_c=ambient,
        pv_kw=pv_kw,
        import_price=import_price,
        export_price=export_price,
        grid_ef=grid_ef,
        t_warm_c=t_warm_c,
        t_cold_c=t_cold_c,
        hx_delta_t_c=hx_delta_t_c,
        rho_water_kg_m3=rho_water,
        cp_water_kj_kg_k=cp_water,
        eta_recovery=eta_recovery,
        max_well_flow_m3_per_h=max_well_flow,
        well_pump_head_m=well_pump_head,
        eta_well_pump=eta_well_pump,
        hp_max_th_kw=hp_max_th_kw,
        t_heating_supply_c=t_heating_supply_c,
        hp_eta_carnot=hp_eta_carnot,
        hp_cop_min=hp_cop_min,
        hp_cop_max=hp_cop_max,
        free_cooling_max_th_kw=free_cooling_max_th_kw,
        free_cooling_circ_specific_elec=free_cooling_circ_specific_elec,
        aux_heat_eta=aux_heat_eta,
        aux_heat_mode=aux_heat_mode_raw,
        gas_price_eur_per_kwh=gas_price,
        gas_ef_kg_per_kwh=gas_ef,
        aux_chiller_eer=aux_chiller_eer,
        grid_export_limit_kw=grid_export_limit_kw,
        max_imbalance_ratio=max_imbalance_ratio,
        regeneration_enabled=regeneration_enabled,
        regen_max_th_kw=regen_max_th_kw,
        regen_specific_elec=regen_specific_elec,
        regen_min_warm_ambient_c=regen_min_warm_ambient_c,
        regen_max_cold_ambient_c=regen_max_cold_ambient_c,
        baseline_ashp_max_th_kw=baseline_ashp_max_th_kw,
        baseline_ashp_eta_carnot=baseline_ashp_eta_carnot,
        baseline_ashp_hx_delta_t_c=baseline_ashp_hx_delta_t_c,
        baseline_ashp_cop_min=baseline_ashp_cop_min,
        baseline_ashp_cop_max=baseline_ashp_cop_max,
        baseline_chiller_eer=baseline_chiller_eer,
        include_timeseries=include_timeseries,
    )


# ---------------------------------------------------------------------------
# Internal electrical grid netting helper
# ---------------------------------------------------------------------------


def _net_grid_step(
    total_elec_load_kw: float,
    pv_kw: float,
    grid_export_limit_kw: float | None,
) -> tuple[float, float, float]:
    """Return ``(grid_import_kw, grid_export_kw, pv_curtailed_kw)``."""
    net = total_elec_load_kw - pv_kw
    if net >= 0.0:
        return net, 0.0, 0.0
    surplus = -net
    if grid_export_limit_kw is None:
        return 0.0, surplus, 0.0
    export_kw = min(surplus, grid_export_limit_kw)
    return 0.0, export_kw, surplus - export_kw


# ---------------------------------------------------------------------------
# Least-cost active thermal regeneration scheduler
# ---------------------------------------------------------------------------


def _compute_tranche_fills(
    tranches: list[tuple[float, float]],
    alloc_kw: float,
) -> tuple[list[float], int]:
    """Decompose ``alloc_kw`` sequentially across a step's physical tranches."""
    rem = alloc_kw
    fills: list[float] = [0.0] * len(tranches)
    top_idx = -1
    for k, (_price, width) in enumerate(tranches):
        if rem <= 1e-12:
            break
        take = rem if rem <= width else width
        fills[k] = take
        rem -= take
        if take > 1e-12:
            top_idx = k
    return fills, top_idx


def _optimize_non_convex_regeneration(
    *,
    non_convex_steps: list[int],
    step_tranches: dict[int, list[tuple[float, float]]],
    step_max_regen: list[float],
    regen_th_kw: list[float],
    zero_opp_eligible: list[int],
    pre_regen_elec_kw: list[float],
    pv_kw: list[float],
    import_price: list[float],
    export_price: list[float],
    export_limit: float | None,
    m_elec_normal: float,
) -> None:
    """Post-allocation swap pass for non-convex PV + negative-price steps.

    Moves regeneration thermal power between zero-opposite-flow steps (preserving
    exact aquifer ``Q_ext`` / ``Q_inj`` totals) whenever unlocking a deeper,
    cheaper tranche on a non-convex step strictly reduces exact electricity cost.
    """

    def _step_cost_rate(t: int, x_kw: float) -> float:
        p_load = pre_regen_elec_kw[t] + x_kw * m_elec_normal
        p_imp, p_exp, _ = _net_grid_step(p_load, pv_kw[t], export_limit)
        return p_imp * import_price[t] - p_exp * export_price[t]

    filled: dict[int, list[float]] = {}
    top_idx: dict[int, int] = {}
    donor_gen: dict[int, int] = {}
    recv_gen: dict[int, int] = {}
    # Max-heap over each active donor's best withdrawal price:
    # (-eff_price, -step, step, k, gen) where k == -1 means full-eviction of step
    donor_heap: list[tuple[float, int, int, int, int]] = []
    # Min-heap over each step's lowest unfilled frontier tranche:
    # (price, step, step, k, gen)
    recv_heap: list[tuple[float, int, int, int, int]] = []

    def _push_donor(t: int) -> None:
        gen = donor_gen.get(t, 0) + 1
        donor_gen[t] = gen
        t_top = top_idx[t]
        if t_top < 0:
            return
        x_t = regen_th_kw[t]
        if x_t <= 1e-12:
            return
        p_top = step_tranches[t][t_top][0]
        p_avg = (_step_cost_rate(t, x_t) - _step_cost_rate(t, 0.0)) / (
            x_t * m_elec_normal
        )
        if p_avg > p_top + 1e-12:
            heapq.heappush(donor_heap, (-p_avg, -t, t, -1, gen))
        else:
            heapq.heappush(donor_heap, (-p_top, -t, t, t_top, gen))

    def _push_recv(t: int) -> None:
        gen = recv_gen.get(t, 0) + 1
        recv_gen[t] = gen
        if step_max_regen[t] - regen_th_kw[t] <= 1e-12:
            return
        tr = step_tranches[t]
        f_list = filled[t]
        for k, (p_k, w_k) in enumerate(tr):
            if w_k - f_list[k] > 1e-12:
                heapq.heappush(recv_heap, (p_k, t, t, k, gen))
                return

    for t in zero_opp_eligible:
        tr = step_tranches[t]
        f_list, t_top = _compute_tranche_fills(tr, regen_th_kw[t])
        filled[t] = f_list
        top_idx[t] = t_top
        _push_donor(t)
        _push_recv(t)

    if not donor_heap:
        return

    # Sort non-convex candidates by their lowest reachable tranche price ascending
    candidates = sorted(
        non_convex_steps,
        key=lambda t: (min(p for p, _w in step_tranches[t]), t),
    )

    max_passes = min(len(candidates) + 3, 8)
    for _pass_idx in range(max_passes):
        improved = False

        for a in candidates:
            x_a = regen_th_kw[a]
            rem_a = step_max_regen[a] - x_a
            if rem_a <= 1e-12:
                continue

            tr_a = step_tranches[a]
            # Find lowest price among remaining unfilled tranches of receiver a
            cum_w = 0.0
            min_rem_price = math.inf
            breakpoints: list[float] = []
            for p_k, w_k in tr_a:
                end_k = cum_w + w_k
                if end_k > x_a + 1e-12:
                    if p_k < min_rem_price:
                        min_rem_price = p_k
                    bp = min(rem_a, end_k - x_a)
                    if bp > 1e-12 and (not breakpoints or bp > breakpoints[-1] + 1e-12):
                        breakpoints.append(bp)
                cum_w = end_k
            if not breakpoints:
                continue

            # Peek top valid donor (excluding a) for O(1) early-skip pruning
            saved_for_a: list[tuple[float, int, int, int, int]] = []
            top_donor_price = -math.inf
            while donor_heap:
                neg_p, _neg_b, b, k, gen = donor_heap[0]
                if gen != donor_gen.get(b, -1):
                    heapq.heappop(donor_heap)
                    continue
                if b == a:
                    saved_for_a.append(heapq.heappop(donor_heap))
                    continue
                top_donor_price = -neg_p
                break

            if top_donor_price == -math.inf:
                for entry in saved_for_a:
                    heapq.heappush(donor_heap, entry)
                continue

            if min_rem_price >= top_donor_price - 1e-12:
                for entry in saved_for_a:
                    heapq.heappush(donor_heap, entry)
                continue

            # Pull only donors strictly more expensive than min_rem_price (up to rem_a)
            pulled: list[tuple[int, float]] = []
            full_evict_donors: list[tuple[int, float]] = []
            touched_donors: set[int] = set()
            sim_gen: dict[int, int] = {}
            sim_full_avail: dict[int, float] = {}
            cum_pulled = 0.0
            while donor_heap and cum_pulled < rem_a - 1e-12:
                neg_p, _neg_b, b, k, gen = donor_heap[0]
                exp_gen = sim_gen.get(b, donor_gen.get(b, -1))
                if gen != exp_gen:
                    heapq.heappop(donor_heap)
                    continue
                if b == a:
                    saved_for_a.append(heapq.heappop(donor_heap))
                    continue
                if -neg_p <= min_rem_price + 1e-12:
                    break
                heapq.heappop(donor_heap)
                touched_donors.add(b)
                if k == -1:
                    avail = sim_full_avail.get(b, regen_th_kw[b])
                    pulled.append((b, avail))
                    if regen_th_kw[b] <= rem_a + 1e-12:
                        full_evict_donors.append((b, regen_th_kw[b]))
                    cum_pulled += avail
                    sim_gen[b] = -2  # exhausted for this lookahead
                else:
                    avail = filled[b][k]
                    pulled.append((b, avail))
                    cum_pulled += avail
                    if k - 1 >= 0 and filled[b][k - 1] > 1e-12:
                        next_gen = -(k + 10)
                        sim_gen[b] = next_gen
                        rem_x = math.fsum(filled[b][:k])
                        p_next = step_tranches[b][k - 1][0]
                        p_avg_rem = (
                            (_step_cost_rate(b, rem_x) - _step_cost_rate(b, 0.0))
                            / (rem_x * m_elec_normal)
                            if rem_x > 1e-12
                            else p_next
                        )
                        if p_avg_rem > p_next + 1e-12:
                            sim_full_avail[b] = rem_x
                            heapq.heappush(
                                donor_heap,
                                (-p_avg_rem, -b, b, -1, next_gen),
                            )
                        else:
                            heapq.heappush(
                                donor_heap,
                                (-p_next, -b, b, k - 1, next_gen),
                            )
                    else:
                        sim_gen[b] = -2

            if cum_pulled <= 1e-12:
                for entry in saved_for_a:
                    heapq.heappush(donor_heap, entry)
                for b in touched_donors:
                    _push_donor(b)
                continue

            # Exact piecewise-linear breakpoints: receiver endpoints + donor endpoints
            max_transfer = rem_a if rem_a <= cum_pulled else cum_pulled
            raw_deltas: list[float] = []
            for bp in breakpoints:
                if bp <= max_transfer + 1e-12:
                    raw_deltas.append(bp if bp <= max_transfer else max_transfer)
            cum_d = 0.0
            for _b, avail in pulled:
                cum_d += avail
                if cum_d <= max_transfer + 1e-12:
                    raw_deltas.append(cum_d if cum_d <= max_transfer else max_transfer)
                else:
                    raw_deltas.append(max_transfer)
                    break
            raw_deltas.sort()
            cand_deltas: list[float] = []
            for d_val in raw_deltas:
                if d_val > 1e-12 and (
                    not cand_deltas or d_val > cand_deltas[-1] + 1e-12
                ):
                    cand_deltas.append(d_val)

            base_cost_a = _step_cost_rate(a, x_a)
            best_net_dc = 0.0
            best_delta = 0.0

            # Single linear scan over pulled segments to evaluate all sorted breakpoints
            p_idx = 0
            p_used = 0.0
            cur_draws: dict[int, float] = {}
            cur_dc_donors = 0.0
            prev_delta = 0.0

            for delta in cand_deltas:
                inc = delta - prev_delta
                prev_delta = delta
                while inc > 1e-12 and p_idx < len(pulled):
                    b, avail = pulled[p_idx]
                    rem_seg = avail - p_used
                    take = inc if inc <= rem_seg else rem_seg
                    old_d = cur_draws.get(b, 0.0)
                    new_d = old_d + take
                    cur_dc_donors += _step_cost_rate(
                        b, max(0.0, regen_th_kw[b] - old_d)
                    ) - _step_cost_rate(b, max(0.0, regen_th_kw[b] - new_d))
                    cur_draws[b] = new_d
                    p_used += take
                    inc -= take
                    if p_used >= avail - 1e-12:
                        p_idx += 1
                        p_used = 0.0

                dc_a = _step_cost_rate(a, x_a + delta) - base_cost_a
                net_dc = dc_a - cur_dc_donors
                if net_dc < best_net_dc - 1e-12:
                    best_net_dc = net_dc
                    best_delta = delta

            best_donor_draws: dict[int, float] = {}
            if best_delta > 0.0:
                rem_d = best_delta
                for b, avail in pulled:
                    if rem_d <= 1e-12:
                        break
                    take = rem_d if rem_d <= avail else avail
                    best_donor_draws[b] = best_donor_draws.get(b, 0.0) + take
                    rem_d -= take

            # Also evaluate pure all-or-nothing eviction of any non-convex donor in pulled
            # so a partial prefix mix cannot mask a strictly profitable full-donor swap.
            for b_ev, x_ev in full_evict_donors:
                d_ev = x_ev if x_ev <= rem_a else rem_a
                if d_ev <= 1e-12:
                    continue
                dc_a_ev = _step_cost_rate(a, x_a + d_ev) - base_cost_a
                dc_b_ev = _step_cost_rate(b_ev, regen_th_kw[b_ev]) - _step_cost_rate(
                    b_ev, max(0.0, regen_th_kw[b_ev] - d_ev)
                )
                net_ev = dc_a_ev - dc_b_ev
                if net_ev < best_net_dc - 1e-12:
                    best_net_dc = net_ev
                    best_delta = d_ev
                    best_donor_draws = {b_ev: d_ev}

            if best_delta > 0.0:
                improved = True
                regen_th_kw[a] = min(step_max_regen[a], x_a + best_delta)
                f_a, top_a = _compute_tranche_fills(tr_a, regen_th_kw[a])
                filled[a] = f_a
                top_idx[a] = top_a
                _push_donor(a)
                _push_recv(a)

                for b in touched_donors:
                    d_b = best_donor_draws.get(b, 0.0)
                    if d_b > 0.0:
                        regen_th_kw[b] = max(0.0, regen_th_kw[b] - d_b)
                        f_b, top_b = _compute_tranche_fills(
                            step_tranches[b], regen_th_kw[b]
                        )
                        filled[b] = f_b
                        top_idx[b] = top_b
                        _push_recv(b)
                    _push_donor(b)
            else:
                for entry in saved_for_a:
                    heapq.heappush(donor_heap, entry)
                for b in touched_donors:
                    _push_donor(b)

        # Frontier rebalance sweep over ALL zero_opp_eligible receivers (incl. convex):
        # reallocates any stranded expensive remainder to cheaper active frontiers.
        blocked_donors: list[int] = []
        while donor_heap and recv_heap:
            # Find highest-priced valid donor
            d_entry: tuple[float, int, int, int, int] | None = None
            while donor_heap:
                cand = donor_heap[0]
                if cand[4] != donor_gen.get(cand[2], -1):
                    heapq.heappop(donor_heap)
                    continue
                d_entry = cand
                break
            if d_entry is None:
                break
            neg_p_d, _neg_b, b, k_d, _g_d = d_entry
            p_d = -neg_p_d

            # Find lowest-priced valid receiver (excluding b)
            saved_recv: list[tuple[float, int, int, int, int]] = []
            r_entry: tuple[float, int, int, int, int] | None = None
            while recv_heap:
                rcand = recv_heap[0]
                if rcand[4] != recv_gen.get(rcand[2], -1):
                    heapq.heappop(recv_heap)
                    continue
                if rcand[2] == b:
                    saved_recv.append(heapq.heappop(recv_heap))
                    continue
                r_entry = rcand
                break
            if r_entry is None:
                for entry in saved_recv:
                    heapq.heappush(recv_heap, entry)
                heapq.heappop(donor_heap)
                blocked_donors.append(b)
                continue

            p_r, _a_ord, a, k_r, _g_r = r_entry
            if p_d <= p_r + 1e-12:
                for entry in saved_recv:
                    heapq.heappush(recv_heap, entry)
                if saved_recv:
                    heapq.heappop(donor_heap)
                    blocked_donors.append(b)
                    continue
                break

            if k_d >= 0:
                heapq.heappop(donor_heap)
                heapq.heappop(recv_heap)
                for entry in saved_recv:
                    heapq.heappush(recv_heap, entry)
                avail_d = filled[b][k_d]
                avail_r = min(
                    step_max_regen[a] - regen_th_kw[a],
                    step_tranches[a][k_r][1] - filled[a][k_r],
                )
                delta = avail_d if avail_d <= avail_r else avail_r
                if delta > 1e-12:
                    improved = True
                    regen_th_kw[b] = max(0.0, regen_th_kw[b] - delta)
                    regen_th_kw[a] = min(step_max_regen[a], regen_th_kw[a] + delta)
                    f_b, top_b = _compute_tranche_fills(
                        step_tranches[b], regen_th_kw[b]
                    )
                    filled[b] = f_b
                    top_idx[b] = top_b
                    f_a, top_a = _compute_tranche_fills(
                        step_tranches[a], regen_th_kw[a]
                    )
                    filled[a] = f_a
                    top_idx[a] = top_a
                    _push_donor(b)
                    _push_recv(b)
                    _push_donor(a)
                    _push_recv(a)
                else:
                    blocked_donors.append(b)
            else:
                # Full-eviction non-convex donor b: pull cheaper receivers up to x_b
                heapq.heappop(donor_heap)
                x_b = regen_th_kw[b]
                pulled_r: list[tuple[int, float]] = []
                touched_r: set[int] = set()
                sim_r_gen: dict[int, int] = {}
                cum_r = 0.0
                while recv_heap and cum_r < x_b - 1e-12:
                    pr_i, _ord_i, ai, ki, gi = recv_heap[0]
                    exp_gi = sim_r_gen.get(ai, recv_gen.get(ai, -1))
                    if gi != exp_gi:
                        heapq.heappop(recv_heap)
                        continue
                    if ai == b:
                        saved_recv.append(heapq.heappop(recv_heap))
                        continue
                    if pr_i >= p_d - 1e-12:
                        break
                    heapq.heappop(recv_heap)
                    touched_r.add(ai)
                    avail_ri = step_tranches[ai][ki][1] - filled[ai][ki]
                    if avail_ri > 1e-12:
                        pulled_r.append((ai, avail_ri))
                        cum_r += avail_ri
                    nxt_k = ki + 1
                    tr_ai = step_tranches[ai]
                    if (
                        nxt_k < len(tr_ai)
                        and tr_ai[nxt_k][1] - filled[ai][nxt_k] > 1e-12
                    ):
                        ng = -(nxt_k + 10)
                        sim_r_gen[ai] = ng
                        heapq.heappush(recv_heap, (tr_ai[nxt_k][0], ai, ai, nxt_k, ng))
                    else:
                        sim_r_gen[ai] = -2

                for entry in saved_recv:
                    heapq.heappush(recv_heap, entry)

                # Check exact cost of moving min(x_b, cum_r) from donor b to pulled receivers
                move_d = x_b if x_b <= cum_r else cum_r
                best_evict_d = 0.0
                best_evict_adds: dict[int, float] = {}
                if move_d > 1e-12:
                    adds: dict[int, float] = {}
                    rem_m = move_d
                    for ai, avail_ri in pulled_r:
                        if rem_m <= 1e-12:
                            break
                        take = rem_m if rem_m <= avail_ri else avail_ri
                        adds[ai] = adds.get(ai, 0.0) + take
                        rem_m -= take
                    dc_donor = _step_cost_rate(b, x_b) - _step_cost_rate(
                        b, max(0.0, x_b - move_d)
                    )
                    dc_recvs = math.fsum(
                        _step_cost_rate(
                            ai, min(step_max_regen[ai], regen_th_kw[ai] + add_i)
                        )
                        - _step_cost_rate(ai, regen_th_kw[ai])
                        for ai, add_i in adds.items()
                    )
                    if dc_recvs - dc_donor < -1e-12:
                        best_evict_d = move_d
                        best_evict_adds = adds

                if best_evict_d > 0.0:
                    improved = True
                    regen_th_kw[b] = max(0.0, x_b - best_evict_d)
                    f_b, top_b = _compute_tranche_fills(
                        step_tranches[b], regen_th_kw[b]
                    )
                    filled[b] = f_b
                    top_idx[b] = top_b
                    _push_donor(b)
                    _push_recv(b)
                    for ai in touched_r:
                        add_i = best_evict_adds.get(ai, 0.0)
                        if add_i > 0.0:
                            regen_th_kw[ai] = min(
                                step_max_regen[ai], regen_th_kw[ai] + add_i
                            )
                            f_ai, top_ai = _compute_tranche_fills(
                                step_tranches[ai], regen_th_kw[ai]
                            )
                            filled[ai] = f_ai
                            top_idx[ai] = top_ai
                            _push_donor(ai)
                        _push_recv(ai)
                else:
                    blocked_donors.append(b)
                    for ai in touched_r:
                        _push_recv(ai)

        for b in blocked_donors:
            _push_donor(b)

        if not improved:
            break


def _schedule_regeneration(
    *,
    mode: str,
    cfg: _AtesConfig,
    q_ext_warm_0: list[float],
    q_inj_warm_0: list[float],
    pre_regen_elec_kw: list[float],
    q_well_max_th_kw: float,
    pump_kw_per_kw_th: float,
    q_ext_total_0_kwh: float,
    q_inj_total_0_kwh: float,
) -> tuple[list[float], int, int]:
    """Schedule minimum regeneration thermal power [kW_th] into lowest-cost steps.

    Returns ``(regen_th_kw, eligible_steps, active_steps)`` where ``regen_th_kw``
    contains warm-recharge thermal power for ``mode == "warm_recharge"`` or
    cold-recharge thermal power for ``mode == "cold_recharge"``.
    """
    n = cfg.n_steps
    dt = cfg.step_hours
    r = cfg.max_imbalance_ratio
    one_minus_r = 1.0 - r
    regen_th_kw = [0.0] * n

    if cfg.regen_max_th_kw <= 0.0:
        return regen_th_kw, 0, 0

    ambient = cfg.ambient_temp_c
    import_price = cfg.import_price
    export_price = cfg.export_price
    pv_kw = cfg.pv_kw
    export_limit = cfg.grid_export_limit_kw
    regen_spec_elec = cfg.regen_specific_elec
    regen_cap = cfg.regen_max_th_kw
    is_warm = mode == "warm_recharge"
    min_warm_amb = cfg.regen_min_warm_ambient_c
    max_cold_amb = cfg.regen_max_cold_ambient_c

    step_max_regen: list[float] = [0.0] * n
    step_tranches: dict[int, list[tuple[float, float]]] = {}
    zero_opp_eligible: list[int] = []
    non_convex_steps: list[int] = []
    # Frontier min-heap: (marginal_elec_price_eur_per_kwh, step_idx, tranche_idx)
    frontier_heap: list[tuple[float, int, int]] = []
    eligible_steps = 0

    m_elec_normal = regen_spec_elec + pump_kw_per_kw_th

    for t in range(n):
        if is_warm:
            if ambient[t] < min_warm_amb:
                continue
            same_dir_kw = q_inj_warm_0[t]
            opp_dir_kw = q_ext_warm_0[t]
        else:
            if ambient[t] > max_cold_amb:
                continue
            same_dir_kw = q_ext_warm_0[t]
            opp_dir_kw = q_inj_warm_0[t]

        well_headroom_kw = max(0.0, q_well_max_th_kw - same_dir_kw + opp_dir_kw)
        cap_kw = min(regen_cap, well_headroom_kw)
        if cap_kw <= 0.0:
            continue

        eligible_steps += 1
        step_max_regen[t] = cap_kw

        surplus_pv = max(0.0, pv_kw[t] - pre_regen_elec_kw[t])
        imp_p = import_price[t]
        exp_p = export_price[t]

        # Build exact sequential physical tranches: curtailed PV -> exportable PV -> grid import
        t_tranches: list[tuple[float, float]] = []
        if surplus_pv > 0.0 and m_elec_normal > 0.0:
            rem_cap = cap_kw
            curtailed_pv = (
                max(0.0, surplus_pv - export_limit) if export_limit is not None else 0.0
            )
            exportable_pv = surplus_pv - curtailed_pv
            if curtailed_pv > 0.0:
                th_curt = min(rem_cap, curtailed_pv / m_elec_normal)
                if th_curt > 0.0:
                    t_tranches.append((0.0, th_curt))
                    rem_cap -= th_curt
            if rem_cap > 0.0 and exportable_pv > 0.0:
                th_exp = min(rem_cap, exportable_pv / m_elec_normal)
                if th_exp > 0.0:
                    t_tranches.append((exp_p, th_exp))
                    rem_cap -= th_exp
            if rem_cap > 0.0:
                t_tranches.append((imp_p, rem_cap))
        else:
            t_tranches.append((imp_p, cap_kw))

        step_tranches[t] = t_tranches
        frontier_heap.append((t_tranches[0][0], t, 0))

        if opp_dir_kw == 0.0:
            zero_opp_eligible.append(t)
            for k in range(len(t_tranches) - 1):
                if t_tranches[k + 1][0] < t_tranches[k][0] - 1e-12:
                    non_convex_steps.append(t)
                    break

    if not frontier_heap:
        return regen_th_kw, eligible_steps, 0

    heapq.heapify(frontier_heap)

    # Track running dominant (dom) and minor (min) aquifer energies.
    # Warm recharge reduces dom=Q_ext / increases minor=Q_inj.
    # Cold recharge reduces dom=Q_inj / increases minor=Q_ext.
    if is_warm:
        cur_dom = q_ext_total_0_kwh
        cur_min = q_inj_total_0_kwh
        rem_opp_kw = list(q_ext_warm_0)
    else:
        cur_dom = q_inj_total_0_kwh
        cur_min = q_ext_total_0_kwh
        rem_opp_kw = list(q_inj_warm_0)

    last_touched_step: int | None = None

    while frontier_heap:
        if cur_dom - cur_min <= r * cur_dom:
            break

        _price, t, k = heapq.heappop(frontier_heap)
        tranche_th_kw = step_tranches[t][k][1]
        rem_step_th_kw = step_max_regen[t] - regen_th_kw[t]
        if rem_step_th_kw <= 0.0:
            continue

        e_avail = min(tranche_th_kw, rem_step_th_kw) * dt
        if e_avail <= 0.0:
            continue

        # Segment 1: offset opposite-direction flow in step t (reduces cur_dom)
        e_opp_avail = rem_opp_kw[t] * dt
        e1 = 0.0
        if e_opp_avail > 0.0:
            e1_need = cur_dom - (cur_min / one_minus_r)
            if e1_need > 0.0:
                e1 = min(e_avail, e_opp_avail, e1_need)
                cur_dom -= e1
                rem_opp_kw[t] = max(0.0, rem_opp_kw[t] - e1 / dt)

        # Segment 2: inject directly into same direction (increases cur_min)
        e2 = 0.0
        rem_after_e1 = e_avail - e1
        if rem_after_e1 > 0.0:
            e2_need = one_minus_r * cur_dom - cur_min
            if e2_need > 0.0:
                e2 = min(rem_after_e1, e2_need)
                cur_min += e2

        e_take = e1 + e2
        if e_take > 0.0:
            regen_th_kw[t] += e_take / dt
            if regen_th_kw[t] > step_max_regen[t]:
                regen_th_kw[t] = step_max_regen[t]
            last_touched_step = t

        # Unlock tranche k + 1 of step t only after tranche k is fully consumed
        if e_take >= e_avail - 1e-12 * max(1.0, e_avail):
            next_k = k + 1
            if (
                next_k < len(step_tranches[t])
                and regen_th_kw[t] < step_max_regen[t] - 1e-12
            ):
                heapq.heappush(frontier_heap, (step_tranches[t][next_k][0], t, next_k))

    # Guard against 1-ULP rounding above r on the final partial step when headroom exists
    if last_touched_step is not None and r > 0.0:
        if is_warm:
            ext_chk = math.fsum(
                max(0.0, q_ext_warm_0[t] - regen_th_kw[t]) * dt for t in range(n)
            )
            inj_chk = math.fsum(
                (q_inj_warm_0[t] + max(0.0, regen_th_kw[t] - q_ext_warm_0[t])) * dt
                for t in range(n)
            )
        else:
            inj_chk = math.fsum(
                max(0.0, q_inj_warm_0[t] - regen_th_kw[t]) * dt for t in range(n)
            )
            ext_chk = math.fsum(
                (q_ext_warm_0[t] + max(0.0, regen_th_kw[t] - q_inj_warm_0[t])) * dt
                for t in range(n)
            )
        ratio_chk = abs(aquifer_imbalance_ratio(ext_chk, inj_chk))
        if ratio_chk > r and (ratio_chk - r) <= 1e-9:
            headroom_kw = (
                step_max_regen[last_touched_step] - regen_th_kw[last_touched_step]
            )
            if headroom_kw > 0.0:
                nudge_kwh = max(1e-12, 1e-11 * max(ext_chk, inj_chk))
                regen_th_kw[last_touched_step] += min(headroom_kw, nudge_kwh / dt)

    # Post-allocation swap pass when any step has a non-convex marginal price drop
    if non_convex_steps and m_elec_normal > 0.0:
        _optimize_non_convex_regeneration(
            non_convex_steps=non_convex_steps,
            step_tranches=step_tranches,
            step_max_regen=step_max_regen,
            regen_th_kw=regen_th_kw,
            zero_opp_eligible=zero_opp_eligible,
            pre_regen_elec_kw=pre_regen_elec_kw,
            pv_kw=pv_kw,
            import_price=import_price,
            export_price=export_price,
            export_limit=export_limit,
            m_elec_normal=m_elec_normal,
        )

    active_steps = 0
    for v in regen_th_kw:
        if v > 0.0:
            active_steps += 1
    return regen_th_kw, eligible_steps, active_steps


# ---------------------------------------------------------------------------
# Main public simulation entry point
# ---------------------------------------------------------------------------


def simulate_ates_seasonal_storage(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate an ATES/WKO seasonal aquifer storage system with imbalance compliance.

    Args:
        params: Configuration and time-series dictionary. Required keys:
            - ``heating_demand_kw``: Sequence of heating demand [kW_th] (>= 0).
            - ``cooling_demand_kw``: Sequence of cooling demand [kW_th] (>= 0).
            - ``ambient_temp_c``: Sequence of outdoor temperature [degC].
            Optional keys control doublet temperatures, hydraulics, HP Carnot-Lorentz
            parameters, direct free cooling, auxiliary backup, tariffs, PV, statutory
            imbalance limit (BRL 6000-21), least-cost active regeneration, and
            air-source HP + mechanical chiller baseline comparison.

    Returns:
        Deterministic dictionary containing ``config``, ``energy_summary``,
        ``aquifer_balance`` (before/after regeneration and regeneration stats),
        ``kpis``, ``baseline_summary``, ``conservation``, and (when
        ``include_timeseries=True``) ``timeseries``.
    """
    cfg = _parse_config(params)
    n = cfg.n_steps
    dt = cfg.step_hours

    c_vol = groundwater_thermal_capacity_kw_per_m3h(
        cfg.rho_water_kg_m3, cfg.cp_water_kj_kg_k
    )
    delta_t_nominal_k = cfg.t_warm_c - cfg.t_cold_c
    delta_t_effective_k = cfg.eta_recovery * delta_t_nominal_k
    kw_per_m3h_eff = c_vol * delta_t_effective_k
    q_well_max_th_kw = cfg.max_well_flow_m3_per_h * kw_per_m3h_eff

    # Constant hydraulic pumping factor: kW_e per (m^3/h) and per kW_th of net aquifer exchange
    pump_kw_per_m3h = (
        cfg.rho_water_kg_m3
        * _STANDARD_GRAVITY_M_S2
        * cfg.well_pump_head_m
        / (_SECONDS_PER_HOUR * cfg.eta_well_pump * 1000.0)
    )
    pump_kw_per_kw_th = pump_kw_per_m3h / kw_per_m3h_eff

    # Water-to-water HP COP (constant for nominal warm-well source & heating supply)
    t_hp_source_c = cfg.t_warm_c - cfg.hx_delta_t_c
    hp_cop = carnot_lorentz_cop(
        t_hp_source_c,
        cfg.t_heating_supply_c,
        cfg.hp_eta_carnot,
        cfg.hp_cop_min,
        cfg.hp_cop_max,
    )
    hp_source_frac = 1.0 - (1.0 / hp_cop)

    # Preallocate ATES step arrays
    hp_th_kw = [0.0] * n
    hp_source_kw = [0.0] * n
    hp_elec_kw = [0.0] * n
    aux_heat_th_kw = [0.0] * n
    aux_heat_elec_kw = [0.0] * n
    aux_heat_gas_kw = [0.0] * n
    ates_cool_th_kw = [0.0] * n
    aux_cool_th_kw = [0.0] * n
    aux_cool_elec_kw = [0.0] * n
    internal_recovery_kw = [0.0] * n
    q_ext_warm_0 = [0.0] * n
    q_inj_warm_0 = [0.0] * n
    free_cool_circ_elec_kw = [0.0] * n
    pre_regen_elec_kw = [0.0] * n
    pre_regen_well_flow = [0.0] * n

    heating_demand = cfg.heating_demand_kw
    cooling_demand = cfg.cooling_demand_kw
    hp_cap = cfg.hp_max_th_kw
    fc_cap = cfg.free_cooling_max_th_kw
    fc_circ_spec = cfg.free_cooling_circ_specific_elec
    aux_heat_eta = cfg.aux_heat_eta
    is_electric_aux = cfg.aux_heat_mode == "electric"
    aux_eer = cfg.aux_chiller_eer

    # -----------------------------------------------------------------------
    # Pass 1: Pre-regeneration ATES dispatch (simultaneous heat recovery + net flow)
    # -----------------------------------------------------------------------
    for t in range(n):
        q_h_dem = heating_demand[t]
        q_c_dem = cooling_demand[t]

        q_hp_des = q_h_dem if q_h_dem <= hp_cap else hp_cap
        q_src_des = q_hp_des * hp_source_frac
        q_c_des = q_c_dem if q_c_dem <= fc_cap else fc_cap

        net_des = q_src_des - q_c_des
        if net_des > q_well_max_th_kw:
            # Warm-well extraction limit active; cooling offsets extraction first
            q_c_ates = q_c_des
            max_hp_from_well = (q_c_ates + q_well_max_th_kw) / hp_source_frac
            q_hp = q_hp_des if q_hp_des <= max_hp_from_well else max_hp_from_well
        elif net_des < -q_well_max_th_kw:
            # Cold-well extraction / warm-well injection limit active; HP offsets first
            q_hp = q_hp_des
            q_hp_src_tmp = q_hp - (q_hp / hp_cop)
            max_c_from_well = q_hp_src_tmp + q_well_max_th_kw
            q_c_ates = q_c_des if q_c_des <= max_c_from_well else max_c_from_well
        else:
            q_hp = q_hp_des
            q_c_ates = q_c_des

        p_hp = (q_hp / hp_cop) if q_hp > 0.0 else 0.0
        q_src = q_hp - p_hp  # Exact first-law identity: p_hp + q_src == q_hp

        q_aux_h = q_h_dem - q_hp
        if q_aux_h < 0.0:
            q_aux_h = 0.0
        if q_aux_h > 0.0:
            if is_electric_aux:
                p_aux_h = q_aux_h / aux_heat_eta
                g_aux_h = 0.0
            else:
                p_aux_h = 0.0
                g_aux_h = q_aux_h / aux_heat_eta
        else:
            p_aux_h = 0.0
            g_aux_h = 0.0

        q_aux_c = q_c_dem - q_c_ates
        if q_aux_c < 0.0:
            q_aux_c = 0.0
        p_aux_c = (q_aux_c / aux_eer) if q_aux_c > 0.0 else 0.0

        q_rec = q_src if q_src <= q_c_ates else q_c_ates
        if q_src >= q_c_ates:
            q_ext = q_src - q_c_ates
            q_inj = 0.0
        else:
            q_ext = 0.0
            q_inj = q_c_ates - q_src

        flow_0 = (q_ext + q_inj) / kw_per_m3h_eff
        p_hyd_0 = flow_0 * pump_kw_per_m3h
        p_circ = q_c_ates * fc_circ_spec

        hp_th_kw[t] = q_hp
        hp_source_kw[t] = q_src
        hp_elec_kw[t] = p_hp
        aux_heat_th_kw[t] = q_aux_h
        aux_heat_elec_kw[t] = p_aux_h
        aux_heat_gas_kw[t] = g_aux_h
        ates_cool_th_kw[t] = q_c_ates
        aux_cool_th_kw[t] = q_aux_c
        aux_cool_elec_kw[t] = p_aux_c
        internal_recovery_kw[t] = q_rec
        q_ext_warm_0[t] = q_ext
        q_inj_warm_0[t] = q_inj
        free_cool_circ_elec_kw[t] = p_circ
        pre_regen_well_flow[t] = flow_0
        pre_regen_elec_kw[t] = p_hp + p_aux_h + p_aux_c + p_hyd_0 + p_circ

    # Pre-regeneration aquifer totals (exact math.fsum)
    q_ext_warm_0_kwh = math.fsum(v * dt for v in q_ext_warm_0)
    q_inj_warm_0_kwh = math.fsum(v * dt for v in q_inj_warm_0)
    imbalance_ratio_0 = aquifer_imbalance_ratio(q_ext_warm_0_kwh, q_inj_warm_0_kwh)
    compliant_before = abs(imbalance_ratio_0) <= cfg.max_imbalance_ratio + 1e-12
    total_well_vol_0_m3 = math.fsum(v * dt for v in pre_regen_well_flow)

    # -----------------------------------------------------------------------
    # Pass 2: Statutory BRL 6000-21 Active Thermal Regeneration (if needed)
    # -----------------------------------------------------------------------
    regen_heat_th_kw = [0.0] * n
    regen_cold_th_kw = [0.0] * n
    regen_mode = "none"
    regen_required_kwh = 0.0
    regen_eligible_steps = 0
    regen_active_steps = 0

    if not compliant_before:
        if q_ext_warm_0_kwh > q_inj_warm_0_kwh:
            regen_required_kwh = max(
                0.0,
                (1.0 - cfg.max_imbalance_ratio) * q_ext_warm_0_kwh - q_inj_warm_0_kwh,
            )
            if cfg.regeneration_enabled:
                regen_mode = "warm_recharge"
                (
                    regen_heat_th_kw,
                    regen_eligible_steps,
                    regen_active_steps,
                ) = _schedule_regeneration(
                    mode="warm_recharge",
                    cfg=cfg,
                    q_ext_warm_0=q_ext_warm_0,
                    q_inj_warm_0=q_inj_warm_0,
                    pre_regen_elec_kw=pre_regen_elec_kw,
                    q_well_max_th_kw=q_well_max_th_kw,
                    pump_kw_per_kw_th=pump_kw_per_kw_th,
                    q_ext_total_0_kwh=q_ext_warm_0_kwh,
                    q_inj_total_0_kwh=q_inj_warm_0_kwh,
                )
        else:
            regen_required_kwh = max(
                0.0,
                (1.0 - cfg.max_imbalance_ratio) * q_inj_warm_0_kwh - q_ext_warm_0_kwh,
            )
            if cfg.regeneration_enabled:
                regen_mode = "cold_recharge"
                (
                    regen_cold_th_kw,
                    regen_eligible_steps,
                    regen_active_steps,
                ) = _schedule_regeneration(
                    mode="cold_recharge",
                    cfg=cfg,
                    q_ext_warm_0=q_ext_warm_0,
                    q_inj_warm_0=q_inj_warm_0,
                    pre_regen_elec_kw=pre_regen_elec_kw,
                    q_well_max_th_kw=q_well_max_th_kw,
                    pump_kw_per_kw_th=pump_kw_per_kw_th,
                    q_ext_total_0_kwh=q_ext_warm_0_kwh,
                    q_inj_total_0_kwh=q_inj_warm_0_kwh,
                )

    # -----------------------------------------------------------------------
    # Pass 3: Final ATES aquifer flows, electrical balance, & conservation check
    # -----------------------------------------------------------------------
    q_ext_warm_kw = [0.0] * n
    q_inj_warm_kw = [0.0] * n
    well_flow_m3_per_h = [0.0] * n
    well_hyd_pump_elec_kw = [0.0] * n
    well_pump_elec_kw = [0.0] * n
    regen_elec_kw = [0.0] * n
    total_elec_load_kw = [0.0] * n
    grid_import_kw = [0.0] * n
    grid_export_kw = [0.0] * n
    pv_curtailed_kw = [0.0] * n

    # Separate pre-regen hydraulic pump shares for heating/cooling SPF breakdown
    ext_pump_elec_for_spf = [0.0] * n
    inj_pump_elec_for_spf = [0.0] * n

    pv = cfg.pv_kw
    export_limit = cfg.grid_export_limit_kw
    regen_spec = cfg.regen_specific_elec

    max_heat_err = 0.0
    max_cool_err = 0.0
    max_elec_err = 0.0
    max_aq_err = 0.0
    max_heat_scale = 0.0
    max_cool_scale = 0.0
    max_elec_scale = 0.0
    max_aq_scale = 0.0

    for t in range(n):
        q_rh = regen_heat_th_kw[t]
        q_rc = regen_cold_th_kw[t]
        q_src = hp_source_kw[t]
        q_c_ates = ates_cool_th_kw[t]

        net_warm = (q_src + q_rc) - (q_c_ates + q_rh)
        if net_warm >= 0.0:
            q_ext = net_warm
            q_inj = 0.0
        else:
            q_ext = 0.0
            q_inj = -net_warm

        flow = (q_ext + q_inj) / kw_per_m3h_eff
        p_hyd = flow * pump_kw_per_m3h
        p_circ = free_cool_circ_elec_kw[t]
        p_pump = p_hyd + p_circ
        p_regen = (q_rh + q_rc) * regen_spec

        p_load = (
            hp_elec_kw[t] + aux_heat_elec_kw[t] + aux_cool_elec_kw[t] + p_pump + p_regen
        )
        p_imp, p_exp, p_curt = _net_grid_step(p_load, pv[t], export_limit)

        q_ext_warm_kw[t] = q_ext
        q_inj_warm_kw[t] = q_inj
        well_flow_m3_per_h[t] = flow
        well_hyd_pump_elec_kw[t] = p_hyd
        well_pump_elec_kw[t] = p_pump
        regen_elec_kw[t] = p_regen
        total_elec_load_kw[t] = p_load
        grid_import_kw[t] = p_imp
        grid_export_kw[t] = p_exp
        pv_curtailed_kw[t] = p_curt

        # Pre-regen well pumping attributed to heating vs cooling for subsystem SPFs
        if q_ext_warm_0[t] > 0.0:
            ext_pump_elec_for_spf[t] = pre_regen_well_flow[t] * pump_kw_per_m3h
        elif q_inj_warm_0[t] > 0.0:
            inj_pump_elec_for_spf[t] = pre_regen_well_flow[t] * pump_kw_per_m3h

        # Track per-step exact conservation residuals
        h_err = abs((hp_th_kw[t] + aux_heat_th_kw[t]) - heating_demand[t])
        if h_err > max_heat_err:
            max_heat_err = h_err
        if heating_demand[t] > max_heat_scale:
            max_heat_scale = heating_demand[t]

        c_err = abs((q_c_ates + aux_cool_th_kw[t]) - cooling_demand[t])
        if c_err > max_cool_err:
            max_cool_err = c_err
        if cooling_demand[t] > max_cool_scale:
            max_cool_scale = cooling_demand[t]

        e_lhs = p_imp - p_exp + pv[t]
        e_rhs = p_load + p_curt
        e_err = abs(e_lhs - e_rhs)
        if e_err > max_elec_err:
            max_elec_err = e_err
        e_scale = max(abs(e_lhs), abs(e_rhs), pv[t], p_load)
        if e_scale > max_elec_scale:
            max_elec_scale = e_scale

        aq_lhs = (q_src + q_rc) - (q_c_ates + q_rh)
        aq_rhs = q_ext - q_inj
        aq_err = abs(aq_lhs - aq_rhs)
        if aq_err > max_aq_err:
            max_aq_err = aq_err
        aq_scale = max(q_src + q_rc, q_c_ates + q_rh, q_ext + q_inj)
        if aq_scale > max_aq_scale:
            max_aq_scale = aq_scale

    # -----------------------------------------------------------------------
    # Pass 4: Baseline simulation (Air-Source HP + Mechanical Chiller)
    # -----------------------------------------------------------------------
    b_ashp_cop = [0.0] * n
    b_hp_th_kw = [0.0] * n
    b_hp_elec_kw = [0.0] * n
    b_aux_heat_th_kw = [0.0] * n
    b_aux_heat_elec_kw = [0.0] * n
    b_aux_heat_gas_kw = [0.0] * n
    b_cool_elec_kw = [0.0] * n
    b_total_elec_kw = [0.0] * n
    b_grid_import_kw = [0.0] * n
    b_grid_export_kw = [0.0] * n
    b_pv_curtailed_kw = [0.0] * n

    ambient = cfg.ambient_temp_c
    b_hp_cap = cfg.baseline_ashp_max_th_kw
    b_eta_c = cfg.baseline_ashp_eta_carnot
    b_hx_dt = cfg.baseline_ashp_hx_delta_t_c
    b_c_min = cfg.baseline_ashp_cop_min
    b_c_max = cfg.baseline_ashp_cop_max
    b_eer = cfg.baseline_chiller_eer
    t_snk_k = cfg.t_heating_supply_c + _KELVIN_OFFSET

    for t in range(n):
        t_src_k = (ambient[t] - b_hx_dt) + _KELVIN_OFFSET
        if t_snk_k <= t_src_k:
            cop_a = b_c_max
        else:
            cop_raw = b_eta_c * (t_snk_k / (t_snk_k - t_src_k))
            if cop_raw < b_c_min:
                cop_a = b_c_min
            elif cop_raw > b_c_max:
                cop_a = b_c_max
            else:
                cop_a = cop_raw
        b_ashp_cop[t] = cop_a

        q_h_dem = heating_demand[t]
        q_c_dem = cooling_demand[t]

        q_bhp = q_h_dem if q_h_dem <= b_hp_cap else b_hp_cap
        p_bhp = (q_bhp / cop_a) if q_bhp > 0.0 else 0.0
        q_baux = q_h_dem - q_bhp
        if q_baux > 0.0:
            if is_electric_aux:
                p_baux = q_baux / aux_heat_eta
                g_baux = 0.0
            else:
                p_baux = 0.0
                g_baux = q_baux / aux_heat_eta
        else:
            p_baux = 0.0
            g_baux = 0.0

        p_bcool = (q_c_dem / b_eer) if q_c_dem > 0.0 else 0.0
        p_bload = p_bhp + p_baux + p_bcool
        p_bimp, p_bexp, p_bcurt = _net_grid_step(p_bload, pv[t], export_limit)

        b_hp_th_kw[t] = q_bhp
        b_hp_elec_kw[t] = p_bhp
        b_aux_heat_th_kw[t] = q_baux
        b_aux_heat_elec_kw[t] = p_baux
        b_aux_heat_gas_kw[t] = g_baux
        b_cool_elec_kw[t] = p_bcool
        b_total_elec_kw[t] = p_bload
        b_grid_import_kw[t] = p_bimp
        b_grid_export_kw[t] = p_bexp
        b_pv_curtailed_kw[t] = p_bcurt

    # -----------------------------------------------------------------------
    # Pass 5: Exact math.fsum aggregations & KPIs
    # -----------------------------------------------------------------------
    total_heating_kwh = math.fsum(v * dt for v in heating_demand)
    total_cooling_kwh = math.fsum(v * dt for v in cooling_demand)
    total_thermal_kwh = total_heating_kwh + total_cooling_kwh

    hp_heat_kwh = math.fsum(v * dt for v in hp_th_kw)
    hp_source_kwh = math.fsum(v * dt for v in hp_source_kw)
    aux_heat_kwh = math.fsum(v * dt for v in aux_heat_th_kw)
    ates_cool_kwh = math.fsum(v * dt for v in ates_cool_th_kw)
    aux_cool_kwh = math.fsum(v * dt for v in aux_cool_th_kw)
    internal_rec_kwh = math.fsum(v * dt for v in internal_recovery_kw)

    hp_elec_kwh = math.fsum(v * dt for v in hp_elec_kw)
    aux_heat_elec_kwh = math.fsum(v * dt for v in aux_heat_elec_kw)
    aux_heat_gas_kwh = math.fsum(v * dt for v in aux_heat_gas_kw)
    aux_cool_elec_kwh = math.fsum(v * dt for v in aux_cool_elec_kw)
    well_hyd_pump_kwh = math.fsum(v * dt for v in well_hyd_pump_elec_kw)
    free_cool_circ_kwh = math.fsum(v * dt for v in free_cool_circ_elec_kw)
    well_pump_kwh = math.fsum(v * dt for v in well_pump_elec_kw)
    regen_elec_kwh = math.fsum(v * dt for v in regen_elec_kw)
    total_elec_load_kwh = math.fsum(v * dt for v in total_elec_load_kw)

    pv_total_kwh = math.fsum(v * dt for v in pv)
    pv_curtailed_kwh = math.fsum(v * dt for v in pv_curtailed_kw)
    grid_import_kwh = math.fsum(v * dt for v in grid_import_kw)
    grid_export_kwh = math.fsum(v * dt for v in grid_export_kw)

    # Aquifer totals after regeneration
    q_ext_warm_kwh = math.fsum(v * dt for v in q_ext_warm_kw)
    q_inj_warm_kwh = math.fsum(v * dt for v in q_inj_warm_kw)
    imbalance_ratio_after = aquifer_imbalance_ratio(q_ext_warm_kwh, q_inj_warm_kwh)
    compliant_after = abs(imbalance_ratio_after) <= cfg.max_imbalance_ratio + 1e-12
    total_well_vol_m3 = math.fsum(v * dt for v in well_flow_m3_per_h)
    gross_aquifer_thermal_kwh = total_well_vol_m3 * c_vol * delta_t_nominal_k
    effective_aquifer_thermal_kwh = q_ext_warm_kwh + q_inj_warm_kwh
    aquifer_thermal_loss_kwh = max(
        0.0, gross_aquifer_thermal_kwh - effective_aquifer_thermal_kwh
    )

    regen_warm_kwh = math.fsum(v * dt for v in regen_heat_th_kw)
    regen_cold_kwh = math.fsum(v * dt for v in regen_cold_th_kw)
    regen_delivered_kwh = regen_warm_kwh + regen_cold_kwh
    if compliant_after:
        regen_unmet_kwh = 0.0
    elif q_ext_warm_kwh > q_inj_warm_kwh:
        regen_unmet_kwh = max(
            0.0, (1.0 - cfg.max_imbalance_ratio) * q_ext_warm_kwh - q_inj_warm_kwh
        )
    else:
        regen_unmet_kwh = max(
            0.0, (1.0 - cfg.max_imbalance_ratio) * q_inj_warm_kwh - q_ext_warm_kwh
        )

    # Costs and CO2
    import_price = cfg.import_price
    export_price = cfg.export_price
    grid_ef = cfg.grid_ef
    gas_price = cfg.gas_price_eur_per_kwh
    gas_ef = cfg.gas_ef_kg_per_kwh

    ates_total_cost_eur = math.fsum(
        (
            grid_import_kw[t] * import_price[t]
            - grid_export_kw[t] * export_price[t]
            + aux_heat_gas_kw[t] * gas_price
        )
        * dt
        for t in range(n)
    )
    ates_co2_kg = math.fsum(
        (grid_import_kw[t] * grid_ef[t] + aux_heat_gas_kw[t] * gas_ef) * dt
        for t in range(n)
    )

    # Baseline totals
    b_hp_heat_kwh = math.fsum(v * dt for v in b_hp_th_kw)
    b_aux_heat_kwh = math.fsum(v * dt for v in b_aux_heat_th_kw)
    b_hp_elec_kwh = math.fsum(v * dt for v in b_hp_elec_kw)
    b_aux_heat_elec_kwh = math.fsum(v * dt for v in b_aux_heat_elec_kw)
    b_aux_heat_gas_kwh = math.fsum(v * dt for v in b_aux_heat_gas_kw)
    b_cool_elec_kwh = math.fsum(v * dt for v in b_cool_elec_kw)
    b_total_elec_kwh = math.fsum(v * dt for v in b_total_elec_kw)
    b_pv_curtailed_kwh = math.fsum(v * dt for v in b_pv_curtailed_kw)
    b_grid_import_kwh = math.fsum(v * dt for v in b_grid_import_kw)
    b_grid_export_kwh = math.fsum(v * dt for v in b_grid_export_kw)

    b_total_cost_eur = math.fsum(
        (
            b_grid_import_kw[t] * import_price[t]
            - b_grid_export_kw[t] * export_price[t]
            + b_aux_heat_gas_kw[t] * gas_price
        )
        * dt
        for t in range(n)
    )
    b_co2_kg = math.fsum(
        (b_grid_import_kw[t] * grid_ef[t] + b_aux_heat_gas_kw[t] * gas_ef) * dt
        for t in range(n)
    )

    # Peaks & SPFs
    ates_peak_elec_kw = max(total_elec_load_kw)
    ates_peak_grid_import_kw = max(grid_import_kw)
    b_peak_elec_kw = max(b_total_elec_kw)
    b_peak_grid_import_kw = max(b_grid_import_kw)

    ates_total_energy_in_kwh = total_elec_load_kwh + aux_heat_gas_kwh
    ates_spf_system = (
        total_thermal_kwh / ates_total_energy_in_kwh
        if ates_total_energy_in_kwh > 0.0
        else 0.0
    )

    ext_pump_spf_kwh = math.fsum(v * dt for v in ext_pump_elec_for_spf)
    inj_pump_spf_kwh = math.fsum(v * dt for v in inj_pump_elec_for_spf)
    ates_heat_in_kwh = (
        hp_elec_kwh + aux_heat_elec_kwh + aux_heat_gas_kwh + ext_pump_spf_kwh
    )
    ates_spf_heating = (
        total_heating_kwh / ates_heat_in_kwh if ates_heat_in_kwh > 0.0 else 0.0
    )
    ates_cool_in_kwh = aux_cool_elec_kwh + free_cool_circ_kwh + inj_pump_spf_kwh
    ates_spf_cooling = (
        total_cooling_kwh / ates_cool_in_kwh if ates_cool_in_kwh > 0.0 else 0.0
    )

    b_total_energy_in_kwh = b_total_elec_kwh + b_aux_heat_gas_kwh
    b_spf_system = (
        total_thermal_kwh / b_total_energy_in_kwh
        if b_total_energy_in_kwh > 0.0
        else 0.0
    )
    b_mean_ashp_cop = (
        b_hp_heat_kwh / b_hp_elec_kwh
        if b_hp_elec_kwh > 0.0
        else math.fsum(b_ashp_cop) / n
    )

    # Horizon conservation residuals
    horizon_elec_lhs = grid_import_kwh - grid_export_kwh + pv_total_kwh
    horizon_elec_rhs = total_elec_load_kwh + pv_curtailed_kwh
    horizon_elec_err = abs(horizon_elec_lhs - horizon_elec_rhs)
    horizon_elec_scale = max(abs(horizon_elec_lhs), abs(horizon_elec_rhs), pv_total_kwh)

    vol_thermal_kwh = total_well_vol_m3 * kw_per_m3h_eff
    horizon_vol_err = abs(vol_thermal_kwh - effective_aquifer_thermal_kwh)
    horizon_vol_scale = max(vol_thermal_kwh, effective_aquifer_thermal_kwh)

    all_conserved = (
        max_heat_err <= _tolerance(max_heat_scale)
        and max_cool_err <= _tolerance(max_cool_scale)
        and max_elec_err <= _tolerance(max_elec_scale)
        and max_aq_err <= _tolerance(max_aq_scale)
        and horizon_elec_err <= _tolerance(horizon_elec_scale)
        and horizon_vol_err <= _tolerance(horizon_vol_scale)
    )

    result: dict[str, Any] = {
        "config": {
            "n_steps": n,
            "step_hours": dt,
            "t_warm_c": cfg.t_warm_c,
            "t_cold_c": cfg.t_cold_c,
            "delta_t_nominal_k": delta_t_nominal_k,
            "delta_t_effective_k": delta_t_effective_k,
            "eta_recovery": cfg.eta_recovery,
            "max_well_flow_m3_per_h": cfg.max_well_flow_m3_per_h,
            "max_ates_thermal_kw": q_well_max_th_kw,
            "hp_cop_heating": hp_cop,
            "max_imbalance_ratio": cfg.max_imbalance_ratio,
            "regeneration_enabled": cfg.regeneration_enabled,
            "aux_heat_mode": cfg.aux_heat_mode,
        },
        "energy_summary": {
            "total_heating_demand_kwh_th": total_heating_kwh,
            "total_cooling_demand_kwh_th": total_cooling_kwh,
            "total_thermal_delivered_kwh_th": total_thermal_kwh,
            "hp_heat_kwh_th": hp_heat_kwh,
            "hp_source_kwh_th": hp_source_kwh,
            "aux_heat_kwh_th": aux_heat_kwh,
            "ates_cool_kwh_th": ates_cool_kwh,
            "aux_cool_kwh_th": aux_cool_kwh,
            "internal_heat_recovery_kwh_th": internal_rec_kwh,
            "hp_elec_kwh": hp_elec_kwh,
            "aux_heat_elec_kwh": aux_heat_elec_kwh,
            "aux_heat_gas_kwh": aux_heat_gas_kwh,
            "aux_cool_elec_kwh": aux_cool_elec_kwh,
            "well_hydraulic_pump_elec_kwh": well_hyd_pump_kwh,
            "free_cooling_circ_elec_kwh": free_cool_circ_kwh,
            "well_pump_elec_kwh": well_pump_kwh,
            "regen_elec_kwh": regen_elec_kwh,
            "total_elec_load_kwh": total_elec_load_kwh,
            "pv_total_kwh": pv_total_kwh,
            "pv_curtailed_kwh": pv_curtailed_kwh,
            "grid_import_kwh": grid_import_kwh,
            "grid_export_kwh": grid_export_kwh,
        },
        "aquifer_balance": {
            "before_regeneration": {
                "q_ext_warm_kwh_th": q_ext_warm_0_kwh,
                "q_inj_warm_kwh_th": q_inj_warm_0_kwh,
                "q_ext_cold_kwh_th": q_inj_warm_0_kwh,
                "q_inj_cold_kwh_th": q_ext_warm_0_kwh,
                "net_imbalance_kwh_th": q_ext_warm_0_kwh - q_inj_warm_0_kwh,
                "total_turnover_kwh_th": q_ext_warm_0_kwh + q_inj_warm_0_kwh,
                "imbalance_ratio": imbalance_ratio_0,
                "max_imbalance_ratio": cfg.max_imbalance_ratio,
                "is_compliant": compliant_before,
                "total_well_volume_m3": total_well_vol_0_m3,
            },
            "after_regeneration": {
                "q_ext_warm_kwh_th": q_ext_warm_kwh,
                "q_inj_warm_kwh_th": q_inj_warm_kwh,
                "q_ext_cold_kwh_th": q_inj_warm_kwh,
                "q_inj_cold_kwh_th": q_ext_warm_kwh,
                "net_imbalance_kwh_th": q_ext_warm_kwh - q_inj_warm_kwh,
                "total_turnover_kwh_th": effective_aquifer_thermal_kwh,
                "imbalance_ratio": imbalance_ratio_after,
                "max_imbalance_ratio": cfg.max_imbalance_ratio,
                "is_compliant": compliant_after,
                "total_well_volume_m3": total_well_vol_m3,
                "gross_aquifer_thermal_kwh_th": gross_aquifer_thermal_kwh,
                "aquifer_thermal_loss_kwh_th": aquifer_thermal_loss_kwh,
            },
            "regeneration": {
                "enabled": cfg.regeneration_enabled,
                "mode": regen_mode,
                "required_kwh_th": regen_required_kwh,
                "delivered_kwh_th": regen_delivered_kwh,
                "warm_recharge_kwh_th": regen_warm_kwh,
                "cold_recharge_kwh_th": regen_cold_kwh,
                "unmet_kwh_th": regen_unmet_kwh,
                "regen_elec_kwh": regen_elec_kwh,
                "eligible_steps": regen_eligible_steps,
                "active_steps": regen_active_steps,
                "restored_compliance": (not compliant_before) and compliant_after,
            },
        },
        "kpis": {
            "ates_total_elec_kwh": total_elec_load_kwh,
            "ates_grid_import_kwh": grid_import_kwh,
            "ates_grid_export_kwh": grid_export_kwh,
            "ates_total_cost_eur": ates_total_cost_eur,
            "ates_peak_elec_kw": ates_peak_elec_kw,
            "ates_peak_grid_import_kw": ates_peak_grid_import_kw,
            "ates_co2_kg": ates_co2_kg,
            "ates_spf_system": ates_spf_system,
            "ates_spf_heating": ates_spf_heating,
            "ates_spf_cooling": ates_spf_cooling,
            "baseline_total_elec_kwh": b_total_elec_kwh,
            "baseline_grid_import_kwh": b_grid_import_kwh,
            "baseline_grid_export_kwh": b_grid_export_kwh,
            "baseline_total_cost_eur": b_total_cost_eur,
            "baseline_peak_elec_kw": b_peak_elec_kw,
            "baseline_peak_grid_import_kw": b_peak_grid_import_kw,
            "baseline_co2_kg": b_co2_kg,
            "baseline_spf_system": b_spf_system,
            "baseline_mean_ashp_cop": b_mean_ashp_cop,
            "electricity_savings_kwh": b_total_elec_kwh - total_elec_load_kwh,
            "grid_import_savings_kwh": b_grid_import_kwh - grid_import_kwh,
            "cost_savings_eur": b_total_cost_eur - ates_total_cost_eur,
            "peak_elec_reduction_kw": b_peak_elec_kw - ates_peak_elec_kw,
            "peak_grid_import_reduction_kw": (
                b_peak_grid_import_kw - ates_peak_grid_import_kw
            ),
            "co2_savings_kg": b_co2_kg - ates_co2_kg,
            "compliant_before_regen": compliant_before,
            "compliant_after_regen": compliant_after,
        },
        "baseline_summary": {
            "hp_heat_kwh_th": b_hp_heat_kwh,
            "aux_heat_kwh_th": b_aux_heat_kwh,
            "cool_kwh_th": total_cooling_kwh,
            "hp_elec_kwh": b_hp_elec_kwh,
            "aux_heat_elec_kwh": b_aux_heat_elec_kwh,
            "aux_heat_gas_kwh": b_aux_heat_gas_kwh,
            "cool_elec_kwh": b_cool_elec_kwh,
            "total_elec_load_kwh": b_total_elec_kwh,
            "pv_curtailed_kwh": b_pv_curtailed_kwh,
            "grid_import_kwh": b_grid_import_kwh,
            "grid_export_kwh": b_grid_export_kwh,
        },
        "conservation": {
            "max_heating_balance_error_kw": max_heat_err,
            "max_cooling_balance_error_kw": max_cool_err,
            "max_electrical_balance_error_kw": max_elec_err,
            "max_aquifer_balance_error_kw": max_aq_err,
            "horizon_electrical_balance_error_kwh": horizon_elec_err,
            "horizon_aquifer_volume_error_kwh_th": horizon_vol_err,
            "all_conserved": all_conserved,
        },
    }

    if cfg.include_timeseries:
        result["timeseries"] = {
            "hp_th_kw": hp_th_kw,
            "hp_source_kw": hp_source_kw,
            "hp_elec_kw": hp_elec_kw,
            "aux_heat_th_kw": aux_heat_th_kw,
            "aux_heat_elec_kw": aux_heat_elec_kw,
            "aux_heat_gas_kw": aux_heat_gas_kw,
            "ates_cool_th_kw": ates_cool_th_kw,
            "aux_cool_th_kw": aux_cool_th_kw,
            "aux_cool_elec_kw": aux_cool_elec_kw,
            "internal_heat_recovery_kw": internal_recovery_kw,
            "regen_heat_th_kw": regen_heat_th_kw,
            "regen_cold_th_kw": regen_cold_th_kw,
            "regen_elec_kw": regen_elec_kw,
            "q_ext_warm_kw": q_ext_warm_kw,
            "q_inj_warm_kw": q_inj_warm_kw,
            "well_flow_m3_per_h": well_flow_m3_per_h,
            "well_hydraulic_pump_elec_kw": well_hyd_pump_elec_kw,
            "free_cooling_circ_elec_kw": free_cool_circ_elec_kw,
            "well_pump_elec_kw": well_pump_elec_kw,
            "total_elec_load_kw": total_elec_load_kw,
            "grid_import_kw": grid_import_kw,
            "grid_export_kw": grid_export_kw,
            "pv_curtailed_kw": pv_curtailed_kw,
            "baseline_ashp_cop": b_ashp_cop,
            "baseline_total_elec_load_kw": b_total_elec_kw,
            "baseline_grid_import_kw": b_grid_import_kw,
            "baseline_grid_export_kw": b_grid_export_kw,
            "baseline_pv_curtailed_kw": b_pv_curtailed_kw,
        }

    return result
