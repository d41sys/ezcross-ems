"""BESS Thermal Management Parasitic COP & Arrhenius Degradation Setpoint Engine.

Pure stdlib-only calculation module (zero DB, zero I/O, zero third-party imports,
deterministic, dict-in / dict-out, math.fsum exclusively, full mypy --strict).

Models containerized utility-scale and C&I Battery Energy Storage Systems (BESS):
1. Coupled 2-Node (Cell-Core + Coolant/Air) Electro-Thermal Container Physics:
   - Arrhenius temperature- and U-shaped SoC-dependent internal resistance
     R_int(T, SoC).
   - Irreversible Joule heat (I^2 * R_int) and reversible Bernardi entropic heat
     (I_chg * T_K * dU/dT), solar enclosure heat gain, and ambient UA heat transfer.
   - Exact 2x2 orthonormal eigendecomposition Exponential Time Differencing
     4th-order Runge-Kutta (ETD4RK) ODE integrator (unconditionally A-stable,
     exact for constant/linear/quadratic forcing, 4th-order in nonlinear
     electro-thermal coupling).
2. Air-Cooled vs Liquid-Cooled TMS Architectures:
   - Ambient-temperature-dependent Carnot-fraction cooling COP, pump/fan & BMS
     base auxiliary load, and cold-climate PTC vs heat-pump pre-heating efficiency
     with automatic PTC backup below heat-pump cutoff temperature.
3. Chemistry Presets & Temperature-Dependent Power Derating:
   - Presets for LFP, NMC_622, NMC_811, and LTO (plus custom overrides).
   - Low-temperature charge C-rate derating (lithium-plating protection),
     high-temperature charge/discharge derating, and thermal-runaway safety
     margin tracking.
4. Arrhenius Calendar & Cycle Degradation + Exact O(T log T) Pre-Cooling DP:
   - Time-step-invariant equivalent-time Arrhenius calendar fade
     (A_cal * f_soc(SoC) * exp(-E_a / (R * T_K)) * t^z) and temperature/C-rate-
     dependent cycle fade with cold-charge plating penalty, monetized via
     replacement cost (EUR/kWh) to EoL SoH.
   - Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick
     with lazy exponential decay scaling, lazy linear Arrhenius holding-cost
     slope offset, and exact Fenchel-Rockafellar dual-primal recovery) optimizing
     dynamic container thermal-mass pre-cooling/heating schedules under
     time-varying tariffs (including negative EPEX prices), variable dt_hours,
     ambient temperatures, asymmetric cooling/heating COPs, and Arrhenius
     thermal-aging holding costs.
5. Baseline-Delta KPIs & Static Setpoint Pareto Tradeoff:
   - Apples-to-apples nonlinear 2-node comparison between fixed-setpoint TMS
     baseline and optimal tariff+Arrhenius pre-cooling TMS: auxiliary kWh,
     effective net AC-to-AC RTE (incl. TMS parasitics), annual capacity fade (%),
     thermal-degradation cost (EUR), auxiliary electricity cost (EUR), and
     net savings (EUR).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

# ---------------------------------------------------------------------------
# Physical constants & tolerances
# ---------------------------------------------------------------------------
_KELVIN_OFFSET: Final[float] = 273.15
_GAS_CONSTANT_J_PER_MOL_K: Final[float] = 8.314462618
_T_REF_C: Final[float] = 25.0
_T_REF_K: Final[float] = _T_REF_C + _KELVIN_OFFSET
_HOURS_PER_YEAR: Final[float] = 8760.0
_MIN_ABSOLUTE_TEMP_C: Final[float] = -200.0
_MAX_ABSOLUTE_TEMP_C: Final[float] = 300.0
_LIFT_GUARD_K: Final[float] = 1e-6

# Numerical constants for ETD4RK and Slope Trick DP
_PHI_TAYLOR_THRESHOLD: Final[float] = 1e-3
_SCALE_RENORM_LOW: Final[float] = 1e-50
_SCALE_RENORM_HIGH: Final[float] = 1e50
_GAMMA_DECOUPLE_TOL: Final[float] = 1e-100
_SUBNORMAL_WIDTH_TOL: Final[float] = 1e-300
_MAX_FINITE_SLOPE: Final[float] = 1e250
_HULL_EPS: Final[float] = 1e-13
_KKT_REL_TOL: Final[float] = 1e-11
_FEAS_TOL: Final[float] = 1e-8
_BASE_FEAS_TOL: Final[float] = 1e-6

# Default system sizing & economics
_DEFAULT_ENERGY_CAPACITY_KWH: Final[float] = 2000.0
_DEFAULT_NOMINAL_DC_VOLTAGE_V: Final[float] = 1000.0
_DEFAULT_MAX_C_RATE_CHARGE: Final[float] = 0.5
_DEFAULT_MAX_C_RATE_DISCHARGE: Final[float] = 0.5
_DEFAULT_INVERTER_EFFICIENCY: Final[float] = 0.97
_DEFAULT_EOL_SOH_FRACTION: Final[float] = 0.80
_DEFAULT_INITIAL_SOC: Final[float] = 0.50
_DEFAULT_SOC_MIN: Final[float] = 0.05
_DEFAULT_SOC_MAX: Final[float] = 0.95
_DEFAULT_DT_HOURS: Final[float] = 1.0
_DEFAULT_SOLAR_ABSORPTANCE: Final[float] = 0.60
_DEFAULT_EXT_CONVECTION_W_M2K: Final[float] = 20.0
_DEFAULT_SOLAR_EXPOSED_FRACTION: Final[float] = 0.50
_DEFAULT_BASELINE_COOL_SETPOINT_C: Final[float] = 25.0
_DEFAULT_BASELINE_HEAT_SETPOINT_C: Final[float] = 15.0
_DEFAULT_T_MIN_C: Final[float] = 12.0
_DEFAULT_T_MAX_C: Final[float] = 35.0
_DEFAULT_T_INIT_C: Final[float] = 22.0

_VALID_HEATING_MODES: Final[frozenset[str]] = frozenset({"ptc", "heat_pump"})
_VALID_TERMINAL_MODES: Final[frozenset[str]] = frozenset(
    {"free", "equal_initial", "at_most_initial"}
)

# ---------------------------------------------------------------------------
# Chemistry presets (literature-calibrated: Naumann 2018, Schmalstieg 2014,
# Wang 2011/2014, Xu 2018)
# ---------------------------------------------------------------------------
CHEMISTRY_PRESETS: Final[dict[str, dict[str, float]]] = {
    "lfp": {
        "nominal_cell_voltage_v": 3.20,
        "r_norm_25c": 0.030,
        "ea_resistance_j_per_mol": 18_500.0,
        "k_soc_lo": 0.80,
        "k_soc_hi": 0.50,
        "entropic_du_dt_base_v_per_k": 0.00002,
        "entropic_du_dt_slope_v_per_k": 0.00010,
        "t_chg_cutoff_lo_c": 0.0,
        "t_chg_derate_lo_c": 10.0,
        "t_chg_derate_hi_c": 45.0,
        "t_chg_cutoff_hi_c": 55.0,
        "t_dis_cutoff_lo_c": -20.0,
        "t_dis_derate_lo_c": -5.0,
        "t_dis_derate_hi_c": 50.0,
        "t_dis_cutoff_hi_c": 60.0,
        "t_warning_c": 55.0,
        "t_runaway_onset_c": 195.0,
        "a_cal_per_hour_z": 3.77,
        "ea_cal_j_per_mol": 24_500.0,
        "z_cal": 0.50,
        "soc_stress_coeff": 0.80,
        "b_cyc_per_fec": 14.5,
        "ea_cyc_j_per_mol": 31_000.0,
        "alpha_c_j_per_mol": 370.0,
        "t_plating_threshold_c": 10.0,
        "k_plating_per_c2": 0.025,
        "replacement_cost_eur_per_kwh": 150.0,
        "c_cell_kwh_per_k_per_mwh": 2.60,
    },
    "nmc_622": {
        "nominal_cell_voltage_v": 3.65,
        "r_norm_25c": 0.028,
        "ea_resistance_j_per_mol": 20_500.0,
        "k_soc_lo": 0.90,
        "k_soc_hi": 0.60,
        "entropic_du_dt_base_v_per_k": -0.00005,
        "entropic_du_dt_slope_v_per_k": 0.00018,
        "t_chg_cutoff_lo_c": 0.0,
        "t_chg_derate_lo_c": 10.0,
        "t_chg_derate_hi_c": 40.0,
        "t_chg_cutoff_hi_c": 50.0,
        "t_dis_cutoff_lo_c": -20.0,
        "t_dis_derate_lo_c": -5.0,
        "t_dis_derate_hi_c": 45.0,
        "t_dis_cutoff_hi_c": 55.0,
        "t_warning_c": 50.0,
        "t_runaway_onset_c": 150.0,
        "a_cal_per_hour_z": 95.0,
        "ea_cal_j_per_mol": 32_000.0,
        "z_cal": 0.50,
        "soc_stress_coeff": 1.25,
        "b_cyc_per_fec": 24.0,
        "ea_cyc_j_per_mol": 31_500.0,
        "alpha_c_j_per_mol": 420.0,
        "t_plating_threshold_c": 10.0,
        "k_plating_per_c2": 0.035,
        "replacement_cost_eur_per_kwh": 180.0,
        "c_cell_kwh_per_k_per_mwh": 2.15,
    },
    "nmc_811": {
        "nominal_cell_voltage_v": 3.70,
        "r_norm_25c": 0.026,
        "ea_resistance_j_per_mol": 22_000.0,
        "k_soc_lo": 1.00,
        "k_soc_hi": 0.70,
        "entropic_du_dt_base_v_per_k": -0.00006,
        "entropic_du_dt_slope_v_per_k": 0.00020,
        "t_chg_cutoff_lo_c": 2.0,
        "t_chg_derate_lo_c": 12.0,
        "t_chg_derate_hi_c": 38.0,
        "t_chg_cutoff_hi_c": 48.0,
        "t_dis_cutoff_lo_c": -15.0,
        "t_dis_derate_lo_c": 0.0,
        "t_dis_derate_hi_c": 42.0,
        "t_dis_cutoff_hi_c": 52.0,
        "t_warning_c": 48.0,
        "t_runaway_onset_c": 135.0,
        "a_cal_per_hour_z": 605.0,
        "ea_cal_j_per_mol": 36_000.0,
        "z_cal": 0.50,
        "soc_stress_coeff": 1.50,
        "b_cyc_per_fec": 58.0,
        "ea_cyc_j_per_mol": 33_000.0,
        "alpha_c_j_per_mol": 480.0,
        "t_plating_threshold_c": 12.0,
        "k_plating_per_c2": 0.045,
        "replacement_cost_eur_per_kwh": 195.0,
        "c_cell_kwh_per_k_per_mwh": 1.95,
    },
    "lto": {
        "nominal_cell_voltage_v": 2.30,
        "r_norm_25c": 0.022,
        "ea_resistance_j_per_mol": 12_000.0,
        "k_soc_lo": 0.35,
        "k_soc_hi": 0.35,
        "entropic_du_dt_base_v_per_k": -0.00003,
        "entropic_du_dt_slope_v_per_k": 0.00004,
        "t_chg_cutoff_lo_c": -30.0,
        "t_chg_derate_lo_c": -20.0,
        "t_chg_derate_hi_c": 50.0,
        "t_chg_cutoff_hi_c": 60.0,
        "t_dis_cutoff_lo_c": -30.0,
        "t_dis_derate_lo_c": -20.0,
        "t_dis_derate_hi_c": 55.0,
        "t_dis_cutoff_hi_c": 65.0,
        "t_warning_c": 60.0,
        "t_runaway_onset_c": 210.0,
        "a_cal_per_hour_z": 0.091,
        "ea_cal_j_per_mol": 18_000.0,
        "z_cal": 0.50,
        "soc_stress_coeff": 0.30,
        "b_cyc_per_fec": 0.042,
        "ea_cyc_j_per_mol": 20_000.0,
        "alpha_c_j_per_mol": 180.0,
        "t_plating_threshold_c": -25.0,
        "k_plating_per_c2": 0.002,
        "replacement_cost_eur_per_kwh": 380.0,
        "c_cell_kwh_per_k_per_mwh": 3.10,
    },
}

_CHEMISTRY_ALIASES: Final[dict[str, str]] = {
    "lfp": "lfp",
    "lifepo4": "lfp",
    "nmc_622": "nmc_622",
    "nmc-622": "nmc_622",
    "nmc622": "nmc_622",
    "nmc": "nmc_622",
    "nmc_811": "nmc_811",
    "nmc-811": "nmc_811",
    "nmc811": "nmc_811",
    "lto": "lto",
    "custom": "lfp",
}

# ---------------------------------------------------------------------------
# TMS architecture presets (2 MWh reference container scale; scaled cleanly)
# ---------------------------------------------------------------------------
TMS_ARCHITECTURES: Final[dict[str, dict[str, float]]] = {
    "liquid_cooled": {
        "eta_carnot_cool": 0.42,
        "dt_evap_k": 5.0,
        "dt_cond_k": 8.0,
        "cop_cool_min": 1.20,
        "cop_cool_max": 5.50,
        "eta_ptc": 0.95,
        "eta_carnot_heat": 0.38,
        "dt_hp_evap_k": 6.0,
        "dt_hp_cond_k": 7.0,
        "t_hp_cutoff_c": -15.0,
        "cop_heat_min": 1.30,
        "cop_heat_max": 4.20,
        "c_cool_kwh_per_k_per_mwh": 0.50,
        "ua_cell_cool_kw_per_k_per_mwh": 2.25,
        "ua_amb_kw_per_k_per_mwh": 0.045,
        "base_aux_kw_per_mwh": 0.60,
        "q_cool_max_kw_per_mwh": 22.5,
        "q_heat_max_kw_per_mwh": 10.0,
    },
    "air_cooled": {
        "eta_carnot_cool": 0.34,
        "dt_evap_k": 8.0,
        "dt_cond_k": 10.0,
        "cop_cool_min": 1.00,
        "cop_cool_max": 4.20,
        "eta_ptc": 0.95,
        "eta_carnot_heat": 0.32,
        "dt_hp_evap_k": 8.0,
        "dt_hp_cond_k": 9.0,
        "t_hp_cutoff_c": -12.0,
        "cop_heat_min": 1.15,
        "cop_heat_max": 3.50,
        "c_cool_kwh_per_k_per_mwh": 0.14,
        "ua_cell_cool_kw_per_k_per_mwh": 0.65,
        "ua_amb_kw_per_k_per_mwh": 0.055,
        "base_aux_kw_per_mwh": 0.95,
        "q_cool_max_kw_per_mwh": 18.0,
        "q_heat_max_kw_per_mwh": 9.0,
    },
}

_TMS_ALIASES: Final[dict[str, str]] = {
    "liquid_cooled": "liquid_cooled",
    "liquid-cooled": "liquid_cooled",
    "liquid": "liquid_cooled",
    "air_cooled": "air_cooled",
    "air-cooled": "air_cooled",
    "air": "air_cooled",
}


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    min_inclusive: bool = True,
    max_value: float | None = None,
    max_inclusive: bool = True,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if min_inclusive and out < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {out}")
        if not min_inclusive and out <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {out}")
    if max_value is not None:
        if max_inclusive and out > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {out}")
        if not max_inclusive and out >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {out}")
    return out


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    min_inclusive: bool = True,
    max_value: float | None = None,
    max_inclusive: bool = True,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    return [
        _require_finite_float(
            item,
            f"{name}[{idx}]",
            min_value=min_value,
            min_inclusive=min_inclusive,
            max_value=max_value,
            max_inclusive=max_inclusive,
        )
        for idx, item in enumerate(value)
    ]


def _expand_series(
    value: Any,
    name: str,
    length: int,
    *,
    min_value: float | None = None,
    min_inclusive: bool = True,
    max_value: float | None = None,
    max_inclusive: bool = True,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if isinstance(value, Sequence):
        if len(value) != length:
            raise ValueError(
                f"{name} length ({len(value)}) must match horizon length ({length})"
            )
        return [
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                min_inclusive=min_inclusive,
                max_value=max_value,
                max_inclusive=max_inclusive,
            )
            for idx, item in enumerate(value)
        ]
    scalar = _require_finite_float(
        value,
        name,
        min_value=min_value,
        min_inclusive=min_inclusive,
        max_value=max_value,
        max_inclusive=max_inclusive,
    )
    return [scalar] * length


def _normalize_chemistry(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"chemistry must be a string, got {type(raw).__name__}")
    key = raw.strip().lower()
    if key not in _CHEMISTRY_ALIASES:
        supported = ", ".join(sorted(CHEMISTRY_PRESETS))
        raise ValueError(f"Unknown chemistry {raw!r}; supported: {supported}, custom")
    return _CHEMISTRY_ALIASES[key]


def _normalize_tms_architecture(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"tms_architecture must be a string, got {type(raw).__name__}")
    key = raw.strip().lower()
    if key not in _TMS_ALIASES:
        supported = ", ".join(sorted(TMS_ARCHITECTURES))
        raise ValueError(f"Unknown tms_architecture {raw!r}; supported: {supported}")
    return _TMS_ALIASES[key]


def _normalize_heating_mode(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"heating_mode must be a string, got {type(raw).__name__}")
    key = raw.strip().lower()
    if key not in _VALID_HEATING_MODES:
        supported = ", ".join(sorted(_VALID_HEATING_MODES))
        raise ValueError(f"Unknown heating_mode {raw!r}; supported: {supported}")
    return key


def _normalize_terminal_mode(raw: Any) -> str:
    if not isinstance(raw, str):
        raise ValueError(
            f"terminal_temperature_mode must be a string, got {type(raw).__name__}"
        )
    key = raw.strip().lower()
    if key not in _VALID_TERMINAL_MODES:
        supported = ", ".join(sorted(_VALID_TERMINAL_MODES))
        raise ValueError(
            f"Unknown terminal_temperature_mode {raw!r}; supported: {supported}"
        )
    return key


# ---------------------------------------------------------------------------
# Preset resolution
# ---------------------------------------------------------------------------
def get_chemistry_preset(
    chemistry: str = "lfp",
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """Return a validated copy of chemistry parameters with optional overrides."""
    canon = _normalize_chemistry(chemistry)
    preset = dict(CHEMISTRY_PRESETS[canon])
    if overrides is not None:
        ovr = _require_mapping(overrides, "chemistry_overrides")
        for key, val in ovr.items():
            if not isinstance(key, str) or key not in preset:
                raise ValueError(f"Unknown chemistry override key: {key!r}")
            preset[key] = _require_finite_float(val, f"chemistry_overrides.{key}")
    _validate_chemistry_dict(preset)
    return preset


def _validate_chemistry_dict(chem: Mapping[str, float]) -> None:
    _require_finite_float(
        chem["nominal_cell_voltage_v"],
        "nominal_cell_voltage_v",
        min_value=0.0,
        min_inclusive=False,
    )
    _require_finite_float(
        chem["r_norm_25c"], "r_norm_25c", min_value=0.0, min_inclusive=True
    )
    _require_finite_float(
        chem["ea_resistance_j_per_mol"], "ea_resistance_j_per_mol", min_value=0.0
    )
    _require_finite_float(chem["k_soc_lo"], "k_soc_lo", min_value=0.0)
    _require_finite_float(chem["k_soc_hi"], "k_soc_hi", min_value=0.0)
    if not (
        chem["t_chg_cutoff_lo_c"]
        <= chem["t_chg_derate_lo_c"]
        <= chem["t_chg_derate_hi_c"]
        <= chem["t_chg_cutoff_hi_c"]
    ):
        raise ValueError(
            "Charge derating temperature thresholds must be non-decreasing"
        )
    if not (
        chem["t_dis_cutoff_lo_c"]
        <= chem["t_dis_derate_lo_c"]
        <= chem["t_dis_derate_hi_c"]
        <= chem["t_dis_cutoff_hi_c"]
    ):
        raise ValueError(
            "Discharge derating temperature thresholds must be non-decreasing"
        )
    if chem["t_warning_c"] > chem["t_runaway_onset_c"]:
        raise ValueError("t_warning_c must be <= t_runaway_onset_c")
    _require_finite_float(chem["a_cal_per_hour_z"], "a_cal_per_hour_z", min_value=0.0)
    _require_finite_float(chem["ea_cal_j_per_mol"], "ea_cal_j_per_mol", min_value=0.0)
    _require_finite_float(
        chem["z_cal"], "z_cal", min_value=0.0, min_inclusive=False, max_value=2.0
    )
    _require_finite_float(chem["soc_stress_coeff"], "soc_stress_coeff", min_value=0.0)
    _require_finite_float(chem["b_cyc_per_fec"], "b_cyc_per_fec", min_value=0.0)
    _require_finite_float(chem["ea_cyc_j_per_mol"], "ea_cyc_j_per_mol", min_value=0.0)
    _require_finite_float(chem["alpha_c_j_per_mol"], "alpha_c_j_per_mol", min_value=0.0)
    _require_finite_float(chem["k_plating_per_c2"], "k_plating_per_c2", min_value=0.0)
    _require_finite_float(
        chem["replacement_cost_eur_per_kwh"],
        "replacement_cost_eur_per_kwh",
        min_value=0.0,
    )
    _require_finite_float(
        chem["c_cell_kwh_per_k_per_mwh"],
        "c_cell_kwh_per_k_per_mwh",
        min_value=0.0,
        min_inclusive=False,
    )


def get_tms_architecture_preset(
    architecture: str = "liquid_cooled",
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, float]:
    """Return a validated copy of TMS architecture parameters with optional overrides."""
    canon = _normalize_tms_architecture(architecture)
    preset = dict(TMS_ARCHITECTURES[canon])
    if overrides is not None:
        ovr = _require_mapping(overrides, "tms_overrides")
        for key, val in ovr.items():
            if not isinstance(key, str) or key not in preset:
                raise ValueError(f"Unknown TMS override key: {key!r}")
            preset[key] = _require_finite_float(val, f"tms_overrides.{key}")
    _validate_tms_dict(preset)
    return preset


def _validate_tms_dict(tms: Mapping[str, float]) -> None:
    _require_finite_float(
        tms["eta_carnot_cool"],
        "eta_carnot_cool",
        min_value=0.0,
        min_inclusive=False,
        max_value=1.0,
    )
    _require_finite_float(tms["dt_evap_k"], "dt_evap_k", min_value=0.0)
    _require_finite_float(tms["dt_cond_k"], "dt_cond_k", min_value=0.0)
    cop_c_min = _require_finite_float(
        tms["cop_cool_min"], "cop_cool_min", min_value=0.0, min_inclusive=False
    )
    _require_finite_float(tms["cop_cool_max"], "cop_cool_max", min_value=cop_c_min)
    _require_finite_float(
        tms["eta_ptc"], "eta_ptc", min_value=0.0, min_inclusive=False, max_value=1.0
    )
    _require_finite_float(
        tms["eta_carnot_heat"],
        "eta_carnot_heat",
        min_value=0.0,
        min_inclusive=False,
        max_value=1.0,
    )
    _require_finite_float(tms["dt_hp_evap_k"], "dt_hp_evap_k", min_value=0.0)
    _require_finite_float(tms["dt_hp_cond_k"], "dt_hp_cond_k", min_value=0.0)
    cop_h_min = _require_finite_float(
        tms["cop_heat_min"], "cop_heat_min", min_value=0.0, min_inclusive=False
    )
    _require_finite_float(tms["cop_heat_max"], "cop_heat_max", min_value=cop_h_min)
    _require_finite_float(
        tms["c_cool_kwh_per_k_per_mwh"],
        "c_cool_kwh_per_k_per_mwh",
        min_value=0.0,
        min_inclusive=False,
    )
    _require_finite_float(
        tms["ua_cell_cool_kw_per_k_per_mwh"],
        "ua_cell_cool_kw_per_k_per_mwh",
        min_value=0.0,
    )
    _require_finite_float(
        tms["ua_amb_kw_per_k_per_mwh"], "ua_amb_kw_per_k_per_mwh", min_value=0.0
    )
    _require_finite_float(
        tms["base_aux_kw_per_mwh"], "base_aux_kw_per_mwh", min_value=0.0
    )
    _require_finite_float(
        tms["q_cool_max_kw_per_mwh"], "q_cool_max_kw_per_mwh", min_value=0.0
    )
    _require_finite_float(
        tms["q_heat_max_kw_per_mwh"], "q_heat_max_kw_per_mwh", min_value=0.0
    )


# ---------------------------------------------------------------------------
# 1. Electro-Thermal Cell Physics (R_int, Joule + Entropic Heat, Derating)
# ---------------------------------------------------------------------------
def _default_r_int_ref_ohm(
    r_norm_25c: float,
    energy_capacity_kwh: float,
    nominal_dc_voltage_v: float,
) -> float:
    """Derive pack-level DC internal resistance (Ohm) at 25 C, 50% SoC."""
    # At 1C (P_1C = E_kwh * 1000 W), I_1C^2 * R_ref / P_1C = r_norm_25c
    return (
        r_norm_25c
        * (nominal_dc_voltage_v * nominal_dc_voltage_v)
        / (energy_capacity_kwh * 1000.0)
    )


def _eval_r_int_ohm(
    t_cell_c: float,
    soc: float,
    r_int_ref_ohm: float,
    ea_resistance_j_per_mol: float,
    k_soc_lo: float,
    k_soc_hi: float,
) -> tuple[float, float, float]:
    """Return (r_int_ohm, temp_factor, soc_factor) for cell temperature & SoC."""
    t_k = max(1.0, t_cell_c + _KELVIN_OFFSET)
    exponent = (ea_resistance_j_per_mol / _GAS_CONSTANT_J_PER_MOL_K) * (
        (1.0 / t_k) - (1.0 / _T_REF_K)
    )
    # Guard extreme unphysical exponents while remaining exact over [-80, 250] C
    temp_factor = math.exp(max(-40.0, min(40.0, exponent)))
    soc_clamped = min(1.0, max(0.0, soc))
    d_lo = max(0.0, 0.5 - soc_clamped)
    d_hi = max(0.0, soc_clamped - 0.5)
    soc_factor = 1.0 + k_soc_lo * d_lo * d_lo + k_soc_hi * d_hi * d_hi
    return (r_int_ref_ohm * temp_factor * soc_factor, temp_factor, soc_factor)


def calculate_internal_resistance_ohm(params: Mapping[str, Any]) -> dict[str, float]:
    """Calculate temperature- and SoC-dependent pack DC internal resistance (Ohm).

    Args:
        params: Dict with ``temperature_c`` (°C), ``soc`` ([0, 1]), optional
            ``chemistry`` (default ``"lfp"``), ``chemistry_overrides``,
            ``energy_capacity_kwh`` (kWh), ``nominal_dc_voltage_v`` (V), and
            optional explicit ``r_int_ref_ohm`` (Ohm).

    Returns:
        Dict with ``r_int_ohm``, ``r_int_ref_ohm``, ``temp_factor``, ``soc_factor``.
    """
    p = _require_mapping(params, "params")
    t_c = _require_finite_float(
        p["temperature_c"],
        "temperature_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    soc = _require_finite_float(p["soc"], "soc", min_value=0.0, max_value=1.0)
    chem = get_chemistry_preset(p.get("chemistry", "lfp"), p.get("chemistry_overrides"))
    energy_kwh = _require_finite_float(
        p.get("energy_capacity_kwh", _DEFAULT_ENERGY_CAPACITY_KWH),
        "energy_capacity_kwh",
        min_value=0.0,
        min_inclusive=False,
    )
    v_nom = _require_finite_float(
        p.get("nominal_dc_voltage_v", _DEFAULT_NOMINAL_DC_VOLTAGE_V),
        "nominal_dc_voltage_v",
        min_value=0.0,
        min_inclusive=False,
    )
    if "r_int_ref_ohm" in p and p["r_int_ref_ohm"] is not None:
        r_ref = _require_finite_float(
            p["r_int_ref_ohm"], "r_int_ref_ohm", min_value=0.0
        )
    else:
        r_ref = _default_r_int_ref_ohm(chem["r_norm_25c"], energy_kwh, v_nom)

    r_int, t_fac, s_fac = _eval_r_int_ohm(
        t_c,
        soc,
        r_ref,
        chem["ea_resistance_j_per_mol"],
        chem["k_soc_lo"],
        chem["k_soc_hi"],
    )
    return {
        "r_int_ohm": r_int,
        "r_int_ref_ohm": r_ref,
        "temp_factor": t_fac,
        "soc_factor": s_fac,
    }


def _eval_cell_heat_kw(
    *,
    t_cell_c: float,
    soc: float,
    i_charge_a: float,
    r_int_ref_ohm: float,
    ea_resistance_j_per_mol: float,
    k_soc_lo: float,
    k_soc_hi: float,
    n_series_cells: float,
    du_dt_base: float,
    du_dt_slope: float,
    du_dt_cell_override: float | None,
) -> tuple[float, float, float, float, float]:
    """Return (joule_kw, entropic_kw, total_kw, r_int_ohm, du_dt_cell_v_per_k).

    Uses Bernardi sign convention with charge-positive current ``i_charge_a``
    (positive = charging, negative = discharging):
        Q_joule = I^2 * R_int(T, SoC) / 1000
        Q_entropic = I_chg * T_K * (N_series * dU_cell/dT(SoC)) / 1000
    """
    r_int, _, _ = _eval_r_int_ohm(
        t_cell_c, soc, r_int_ref_ohm, ea_resistance_j_per_mol, k_soc_lo, k_soc_hi
    )
    joule_kw = (i_charge_a * i_charge_a * r_int) / 1000.0
    if du_dt_cell_override is not None:
        du_dt_cell = du_dt_cell_override
    else:
        soc_clamped = min(1.0, max(0.0, soc))
        du_dt_cell = du_dt_base + du_dt_slope * (2.0 * soc_clamped - 1.0)
    t_k = max(1.0, t_cell_c + _KELVIN_OFFSET)
    entropic_kw = (i_charge_a * t_k * n_series_cells * du_dt_cell) / 1000.0
    total_kw = joule_kw + entropic_kw
    return (joule_kw, entropic_kw, total_kw, r_int, du_dt_cell)


def calculate_cell_heat_generation(params: Mapping[str, Any]) -> dict[str, float]:
    """Calculate irreversible Joule and reversible entropic cell heat (kW).

    Power sign convention: ``bess_dc_power_kw > 0`` denotes discharging,
    ``bess_dc_power_kw < 0`` denotes charging. Equivalently, charge-positive
    current ``i_charge_a = -bess_dc_power_kw * 1000 / nominal_dc_voltage_v``
    gives Bernardi reversible heat ``I_chg * T_K * dU_pack/dT``.

    Args:
        params: Dict with ``temperature_c`` (°C), ``soc`` ([0, 1]), and either
            ``bess_dc_power_kw`` (kW, positive=discharge) or ``i_charge_a`` (A,
            positive=charge); optional ``chemistry``, ``chemistry_overrides``,
            ``energy_capacity_kwh``, ``nominal_dc_voltage_v``, ``r_int_ref_ohm``,
            ``entropic_coeff_v_per_k_cell``.

    Returns:
        Dict with ``joule_heat_kw``, ``entropic_heat_kw``, ``total_cell_heat_kw``,
        ``r_int_ohm``, ``du_dt_cell_v_per_k``, ``du_dt_pack_v_per_k``, ``i_charge_a``.
    """
    p = _require_mapping(params, "params")
    t_c = _require_finite_float(
        p["temperature_c"],
        "temperature_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    soc = _require_finite_float(p["soc"], "soc", min_value=0.0, max_value=1.0)
    chem = get_chemistry_preset(p.get("chemistry", "lfp"), p.get("chemistry_overrides"))
    energy_kwh = _require_finite_float(
        p.get("energy_capacity_kwh", _DEFAULT_ENERGY_CAPACITY_KWH),
        "energy_capacity_kwh",
        min_value=0.0,
        min_inclusive=False,
    )
    v_nom = _require_finite_float(
        p.get("nominal_dc_voltage_v", _DEFAULT_NOMINAL_DC_VOLTAGE_V),
        "nominal_dc_voltage_v",
        min_value=0.0,
        min_inclusive=False,
    )
    if "i_charge_a" in p and p["i_charge_a"] is not None:
        i_charge_a = _require_finite_float(p["i_charge_a"], "i_charge_a")
    elif "bess_dc_power_kw" in p and p["bess_dc_power_kw"] is not None:
        p_dc_kw = _require_finite_float(p["bess_dc_power_kw"], "bess_dc_power_kw")
        i_charge_a = -(p_dc_kw * 1000.0) / v_nom
    else:
        raise ValueError("Either bess_dc_power_kw or i_charge_a must be provided")

    if "r_int_ref_ohm" in p and p["r_int_ref_ohm"] is not None:
        r_ref = _require_finite_float(
            p["r_int_ref_ohm"], "r_int_ref_ohm", min_value=0.0
        )
    else:
        r_ref = _default_r_int_ref_ohm(chem["r_norm_25c"], energy_kwh, v_nom)

    du_override: float | None = None
    if (
        "entropic_coeff_v_per_k_cell" in p
        and p["entropic_coeff_v_per_k_cell"] is not None
    ):
        du_override = _require_finite_float(
            p["entropic_coeff_v_per_k_cell"], "entropic_coeff_v_per_k_cell"
        )

    n_series = v_nom / chem["nominal_cell_voltage_v"]
    q_j, q_rev, q_tot, r_int, du_cell = _eval_cell_heat_kw(
        t_cell_c=t_c,
        soc=soc,
        i_charge_a=i_charge_a,
        r_int_ref_ohm=r_ref,
        ea_resistance_j_per_mol=chem["ea_resistance_j_per_mol"],
        k_soc_lo=chem["k_soc_lo"],
        k_soc_hi=chem["k_soc_hi"],
        n_series_cells=n_series,
        du_dt_base=chem["entropic_du_dt_base_v_per_k"],
        du_dt_slope=chem["entropic_du_dt_slope_v_per_k"],
        du_dt_cell_override=du_override,
    )
    return {
        "joule_heat_kw": q_j,
        "entropic_heat_kw": q_rev,
        "total_cell_heat_kw": q_tot,
        "r_int_ohm": r_int,
        "du_dt_cell_v_per_k": du_cell,
        "du_dt_pack_v_per_k": du_cell * n_series,
        "i_charge_a": i_charge_a,
    }


def _trapezoid_derate(
    temp_c: float,
    cutoff_lo: float,
    full_lo: float,
    full_hi: float,
    cutoff_hi: float,
) -> float:
    """Piecewise-linear trapezoidal temperature derating factor in [0, 1]."""
    if temp_c <= cutoff_lo or temp_c >= cutoff_hi:
        return 0.0
    if full_lo <= temp_c <= full_hi:
        return 1.0
    if temp_c < full_lo:
        span = full_lo - cutoff_lo
        return (temp_c - cutoff_lo) / span if span > 0.0 else 1.0
    span = cutoff_hi - full_hi
    return (cutoff_hi - temp_c) / span if span > 0.0 else 1.0


def calculate_power_derating(params: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate temperature-dependent charge/discharge C-rate derating & safety margins.

    Args:
        params: Dict with ``t_cell_c`` (°C), optional ``chemistry`` (default ``"lfp"``)
            and ``chemistry_overrides``.

    Returns:
        Dict with ``charge_derating_factor``, ``discharge_derating_factor``,
        ``plating_risk_active``, ``high_temp_derating_active``,
        ``thermal_warning_active``, ``runaway_margin_c``, ``t_warning_c``,
        ``t_runaway_onset_c``.
    """
    p = _require_mapping(params, "params")
    t_cell = _require_finite_float(
        p["t_cell_c"],
        "t_cell_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    chem = get_chemistry_preset(p.get("chemistry", "lfp"), p.get("chemistry_overrides"))
    chg_fac = _trapezoid_derate(
        t_cell,
        chem["t_chg_cutoff_lo_c"],
        chem["t_chg_derate_lo_c"],
        chem["t_chg_derate_hi_c"],
        chem["t_chg_cutoff_hi_c"],
    )
    dis_fac = _trapezoid_derate(
        t_cell,
        chem["t_dis_cutoff_lo_c"],
        chem["t_dis_derate_lo_c"],
        chem["t_dis_derate_hi_c"],
        chem["t_dis_cutoff_hi_c"],
    )
    return {
        "charge_derating_factor": chg_fac,
        "discharge_derating_factor": dis_fac,
        "plating_risk_active": t_cell < chem["t_chg_derate_lo_c"],
        "high_temp_derating_active": (
            t_cell > chem["t_chg_derate_hi_c"] or t_cell > chem["t_dis_derate_hi_c"]
        ),
        "thermal_warning_active": t_cell >= chem["t_warning_c"],
        "runaway_margin_c": chem["t_runaway_onset_c"] - t_cell,
        "t_warning_c": chem["t_warning_c"],
        "t_runaway_onset_c": chem["t_runaway_onset_c"],
    }


# ---------------------------------------------------------------------------
# 2. TMS Cooling & Heating COP Physics (Liquid-Cooled vs Air-Cooled)
# ---------------------------------------------------------------------------
def _eval_tms_cop(
    t_ambient_c: float,
    t_coolant_ref_c: float,
    tms: Mapping[str, float],
    heating_mode: str,
) -> tuple[float, float, float, str]:
    """Return (cop_cool, cop_heat, carnot_cool_ideal, heating_source)."""
    t_evap_k = max(1.0, (t_coolant_ref_c - tms["dt_evap_k"]) + _KELVIN_OFFSET)
    t_cond_k = max(1.0, (t_ambient_c + tms["dt_cond_k"]) + _KELVIN_OFFSET)
    lift_cool = max(_LIFT_GUARD_K, t_cond_k - t_evap_k)
    carnot_cool = t_evap_k / lift_cool
    cop_cool = min(
        tms["cop_cool_max"],
        max(tms["cop_cool_min"], tms["eta_carnot_cool"] * carnot_cool),
    )

    if heating_mode == "ptc":
        return (cop_cool, tms["eta_ptc"], carnot_cool, "ptc")

    # Reversible heat-pump mode with cold-climate PTC backup below t_hp_cutoff_c
    if t_ambient_c < tms["t_hp_cutoff_c"]:
        return (cop_cool, tms["eta_ptc"], carnot_cool, "ptc_backup")

    t_hp_cond_k = max(1.0, (t_coolant_ref_c + tms["dt_hp_cond_k"]) + _KELVIN_OFFSET)
    t_hp_evap_k = max(1.0, (t_ambient_c - tms["dt_hp_evap_k"]) + _KELVIN_OFFSET)
    lift_heat = max(_LIFT_GUARD_K, t_hp_cond_k - t_hp_evap_k)
    carnot_heat = t_hp_cond_k / lift_heat
    cop_heat = min(
        tms["cop_heat_max"],
        max(tms["cop_heat_min"], tms["eta_carnot_heat"] * carnot_heat),
    )
    return (cop_cool, cop_heat, carnot_cool, "heat_pump")


def calculate_tms_cop(params: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate ambient-temperature-dependent TMS cooling and heating COP.

    Args:
        params: Dict with ``t_ambient_c`` (°C), optional ``t_coolant_ref_c``
            (°C, default 20.0), ``tms_architecture`` (``"liquid_cooled"`` or
            ``"air_cooled"``), ``heating_mode`` (``"ptc"`` or ``"heat_pump"``),
            and ``tms_overrides``.

    Returns:
        Dict with ``cop_cool``, ``cop_heat``, ``carnot_cool_ideal``,
        ``heating_source``.
    """
    p = _require_mapping(params, "params")
    t_amb = _require_finite_float(
        p["t_ambient_c"],
        "t_ambient_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_ref = _require_finite_float(
        p.get("t_coolant_ref_c", 20.0),
        "t_coolant_ref_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    tms = get_tms_architecture_preset(
        p.get("tms_architecture", "liquid_cooled"), p.get("tms_overrides")
    )
    h_mode = _normalize_heating_mode(p.get("heating_mode", "ptc"))
    cop_c, cop_h, carnot_c, h_src = _eval_tms_cop(t_amb, t_ref, tms, h_mode)
    return {
        "cop_cool": cop_c,
        "cop_heat": cop_h,
        "carnot_cool_ideal": carnot_c,
        "heating_source": h_src,
    }


# ---------------------------------------------------------------------------
# 3. Coupled 2-Node (Cell-Core + Coolant/Air) ETD4RK Electro-Thermal ODE
# ---------------------------------------------------------------------------
def _phi_functions(z: float) -> tuple[float, float, float, float]:
    """Compute (phi_0, phi_1, phi_2, phi_3) stably without cancellation near z = 0."""
    e_z = math.exp(z)
    if abs(z) < _PHI_TAYLOR_THRESHOLD:
        z2 = z * z
        z3 = z2 * z
        z4 = z2 * z2
        z5 = z4 * z
        phi1 = 1.0 + z / 2.0 + z2 / 6.0 + z3 / 24.0 + z4 / 120.0 + z5 / 720.0
        phi2 = 0.5 + z / 6.0 + z2 / 24.0 + z3 / 120.0 + z4 / 720.0 + z5 / 5040.0
        phi3 = (
            1.0 / 6.0 + z / 24.0 + z2 / 120.0 + z3 / 720.0 + z4 / 5040.0 + z5 / 40320.0
        )
        return (e_z, phi1, phi2, phi3)
    exm1 = math.expm1(z)
    phi1 = exm1 / z
    phi2 = (phi1 - 1.0) / z
    phi3 = (phi2 - 0.5) / z
    return (e_z, phi1, phi2, phi3)


@dataclass(frozen=True)
class _TwoNodeEigen:
    """Orthonormalized 2x2 eigensystem of the cell-coolant RC matrix A.

    A = V * diag(lam1, lam2) * V_inv where V = C^{-1/2} Q and V_inv = Q^T C^{1/2}.
    """

    lam1: float
    lam2: float
    v11: float
    v12: float
    v21: float
    v22: float
    vi11: float
    vi12: float
    vi21: float
    vi22: float


def _build_two_node_eigen(
    c_cell: float,
    c_cool: float,
    ua_cc: float,
    ua_amb: float,
) -> _TwoNodeEigen:
    """Compute exact, unconditionally well-conditioned 2x2 eigensystem of A."""
    a11 = -ua_cc / c_cell
    a22 = -(ua_cc + ua_amb) / c_cool
    if ua_cc == 0.0:
        return _TwoNodeEigen(
            lam1=a11,
            lam2=a22,
            v11=1.0,
            v12=0.0,
            v21=0.0,
            v22=1.0,
            vi11=1.0,
            vi12=0.0,
            vi21=0.0,
            vi22=1.0,
        )

    s1 = math.sqrt(c_cell)
    s2 = math.sqrt(c_cool)
    beta = ua_cc / (s1 * s2)
    mid = 0.5 * (a11 + a22)
    delta = 0.5 * (a22 - a11)
    rad = math.hypot(delta, beta)
    lam1 = mid - rad
    lam2 = mid + rad

    # First orthonormal eigenvector q1 = (q11, q21) for lam1 (zero cancellation)
    if delta >= 0.0:
        u1 = rad + delta
        u2 = -beta
    else:
        u1 = -beta
        u2 = rad - delta
    norm = math.hypot(u1, u2)
    q11 = u1 / norm
    q21 = u2 / norm
    # Second orthonormal eigenvector q2 = (-q21, q11) for lam2
    q12 = -q21
    q22 = q11

    return _TwoNodeEigen(
        lam1=lam1,
        lam2=lam2,
        v11=q11 / s1,
        v12=q12 / s1,
        v21=q21 / s2,
        v22=q22 / s2,
        vi11=q11 * s1,
        vi12=q21 * s2,
        vi21=q12 * s1,
        vi22=q22 * s2,
    )


@dataclass(frozen=True)
class _ETD4RKStepCoeffs:
    """Precomputed scalar ETD4RK weights for a single substep size h."""

    h: float
    e1: float
    e2: float
    e1_half: float
    e2_half: float
    f1_half: float
    f2_half: float
    w0_1: float
    w0_2: float
    wm_1: float
    wm_2: float
    wc_1: float
    wc_2: float


def _build_etd4rk_coeffs(eig: _TwoNodeEigen, h: float) -> _ETD4RKStepCoeffs:
    z1 = h * eig.lam1
    z2 = h * eig.lam2
    e1, p1_1, p2_1, p3_1 = _phi_functions(z1)
    e2, p1_2, p2_2, p3_2 = _phi_functions(z2)
    e1_h, p1_1h, _, _ = _phi_functions(0.5 * z1)
    e2_h, p1_2h, _, _ = _phi_functions(0.5 * z2)
    return _ETD4RKStepCoeffs(
        h=h,
        e1=e1,
        e2=e2,
        e1_half=e1_h,
        e2_half=e2_h,
        f1_half=0.5 * h * p1_1h,
        f2_half=0.5 * h * p1_2h,
        w0_1=h * (p1_1 - 3.0 * p2_1 + 4.0 * p3_1),
        w0_2=h * (p1_2 - 3.0 * p2_2 + 4.0 * p3_2),
        wm_1=h * (2.0 * p2_1 - 4.0 * p3_1),
        wm_2=h * (2.0 * p2_2 - 4.0 * p3_2),
        wc_1=h * (-p2_1 + 4.0 * p3_1),
        wc_2=h * (-p2_2 + 4.0 * p3_2),
    )


def _integrate_two_node_etd4rk(
    *,
    t_cell_0: float,
    t_cool_0: float,
    t_ambient_c: float,
    dt_hours: float,
    i_charge_a: float,
    soc_0: float,
    soc_rate_per_h: float,
    q_solar_kw: float,
    q_cool_kw: float,
    q_heat_kw: float,
    c_cell: float,
    c_cool: float,
    ua_amb: float,
    eig: _TwoNodeEigen,
    r_int_ref_ohm: float,
    ea_resistance_j_per_mol: float,
    k_soc_lo: float,
    k_soc_hi: float,
    n_series_cells: float,
    du_dt_base: float,
    du_dt_slope: float,
    du_dt_cell_override: float | None,
    n_substeps: int,
    coeffs_override: _ETD4RKStepCoeffs | None = None,
) -> tuple[float, float, float, float, float, float, float, float]:
    """Integrate 2-node electro-thermal ODE via ETD4RK.

    Returns:
        (t_cell_end, t_cool_end, t_cell_avg, t_cool_avg,
         q_joule_avg_kw, q_entropic_avg_kw, q_amb_avg_kw, energy_residual_kwh)
    """
    b_cool = (ua_amb * t_ambient_c + q_solar_kw - q_cool_kw + q_heat_kw) / c_cool

    # Exact closed-form exponential when current is zero (no nonlinear heat)
    if i_charge_a == 0.0:
        z1 = dt_hours * eig.lam1
        z2 = dt_hours * eig.lam2
        e1, p1_1, p2_1, _ = _phi_functions(z1)
        e2, p1_2, p2_2, _ = _phi_functions(z2)
        y1_0 = eig.vi11 * t_cell_0 + eig.vi12 * t_cool_0
        y2_0 = eig.vi21 * t_cell_0 + eig.vi22 * t_cool_0
        g1 = eig.vi12 * b_cool
        g2 = eig.vi22 * b_cool
        y1_end = e1 * y1_0 + dt_hours * p1_1 * g1
        y2_end = e2 * y2_0 + dt_hours * p1_2 * g2
        # Exact time-averaged eigen-state: (1/dt) * int_0^dt (e^{lam s} y0 + s phi1(lam s) g) ds
        # = phi1(z) * y0 + dt * phi2(z) * g
        y1_avg = p1_1 * y1_0 + dt_hours * p2_1 * g1
        y2_avg = p1_2 * y2_0 + dt_hours * p2_2 * g2
        t_cell_end = eig.v11 * y1_end + eig.v12 * y2_end
        t_cool_end = eig.v21 * y1_end + eig.v22 * y2_end
        t_cell_avg = eig.v11 * y1_avg + eig.v12 * y2_avg
        t_cool_avg = eig.v21 * y1_avg + eig.v22 * y2_avg
        q_amb_avg = ua_amb * (t_ambient_c - t_cool_avg)
        d_stored = c_cell * (t_cell_end - t_cell_0) + c_cool * (t_cool_end - t_cool_0)
        d_in = (q_solar_kw + q_amb_avg - q_cool_kw + q_heat_kw) * dt_hours
        return (
            t_cell_end,
            t_cool_end,
            t_cell_avg,
            t_cool_avg,
            0.0,
            0.0,
            q_amb_avg,
            d_stored - d_in,
        )

    # Resolve stiff initial boundary layer [0, 12/|lam1|] cleanly when |lam1|*dt > 8
    stiffness = abs(eig.lam1) * dt_hours
    if coeffs_override is None and stiffness > 8.0 and n_substeps >= 4:
        t_bl = 12.0 / abs(eig.lam1)
        if 1e-12 * dt_hours < t_bl < 0.65 * dt_hours:
            n_bl = max(24, n_substeps)
            n_rem = max(24, n_substeps)
            tc_m, tk_m, tc_a1, tk_a1, qj1, qe1, qa1, res1 = _integrate_two_node_etd4rk(
                t_cell_0=t_cell_0,
                t_cool_0=t_cool_0,
                t_ambient_c=t_ambient_c,
                dt_hours=t_bl,
                i_charge_a=i_charge_a,
                soc_0=soc_0,
                soc_rate_per_h=soc_rate_per_h,
                q_solar_kw=q_solar_kw,
                q_cool_kw=q_cool_kw,
                q_heat_kw=q_heat_kw,
                c_cell=c_cell,
                c_cool=c_cool,
                ua_amb=ua_amb,
                eig=eig,
                r_int_ref_ohm=r_int_ref_ohm,
                ea_resistance_j_per_mol=ea_resistance_j_per_mol,
                k_soc_lo=k_soc_lo,
                k_soc_hi=k_soc_hi,
                n_series_cells=n_series_cells,
                du_dt_base=du_dt_base,
                du_dt_slope=du_dt_slope,
                du_dt_cell_override=du_dt_cell_override,
                n_substeps=n_bl,
                coeffs_override=_build_etd4rk_coeffs(eig, t_bl / n_bl),
            )
            dt_rem = dt_hours - t_bl
            soc_mid = soc_0 + soc_rate_per_h * t_bl
            tc_e, tk_e, tc_a2, tk_a2, qj2, qe2, qa2, res2 = _integrate_two_node_etd4rk(
                t_cell_0=tc_m,
                t_cool_0=tk_m,
                t_ambient_c=t_ambient_c,
                dt_hours=dt_rem,
                i_charge_a=i_charge_a,
                soc_0=soc_mid,
                soc_rate_per_h=soc_rate_per_h,
                q_solar_kw=q_solar_kw,
                q_cool_kw=q_cool_kw,
                q_heat_kw=q_heat_kw,
                c_cell=c_cell,
                c_cool=c_cool,
                ua_amb=ua_amb,
                eig=eig,
                r_int_ref_ohm=r_int_ref_ohm,
                ea_resistance_j_per_mol=ea_resistance_j_per_mol,
                k_soc_lo=k_soc_lo,
                k_soc_hi=k_soc_hi,
                n_series_cells=n_series_cells,
                du_dt_base=du_dt_base,
                du_dt_slope=du_dt_slope,
                du_dt_cell_override=du_dt_cell_override,
                n_substeps=n_rem,
                coeffs_override=_build_etd4rk_coeffs(eig, dt_rem / n_rem),
            )
            w1 = t_bl / dt_hours
            w2 = dt_rem / dt_hours
            return (
                tc_e,
                tk_e,
                w1 * tc_a1 + w2 * tc_a2,
                w1 * tk_a1 + w2 * tk_a2,
                w1 * qj1 + w2 * qj2,
                w1 * qe1 + w2 * qe2,
                w1 * qa1 + w2 * qa2,
                res1 + res2,
            )

    # Split step cleanly at the earliest interior SoC knot in (0.0, 0.5, 1.0)
    if soc_rate_per_h != 0.0:
        t_lo = 1e-12 * dt_hours
        t_hi = (1.0 - 1e-12) * dt_hours
        t_cross = math.inf
        knot_soc = 0.5
        for knot in (0.0, 0.5, 1.0):
            tk = (knot - soc_0) / soc_rate_per_h
            if t_lo < tk < t_hi and tk < t_cross:
                t_cross = tk
                knot_soc = knot
        if math.isfinite(t_cross):
            min_side = min(n_substeps, max(1, n_substeps // 2))
            n1 = max(min_side, round(n_substeps * (t_cross / dt_hours)))
            n2 = max(min_side, round(n_substeps * (1.0 - t_cross / dt_hours)))
            dt1 = t_cross
            dt2 = dt_hours - t_cross
            tc_m, tk_m, tc_a1, tk_a1, qj1, qe1, qa1, res1 = _integrate_two_node_etd4rk(
                t_cell_0=t_cell_0,
                t_cool_0=t_cool_0,
                t_ambient_c=t_ambient_c,
                dt_hours=dt1,
                i_charge_a=i_charge_a,
                soc_0=soc_0,
                soc_rate_per_h=soc_rate_per_h,
                q_solar_kw=q_solar_kw,
                q_cool_kw=q_cool_kw,
                q_heat_kw=q_heat_kw,
                c_cell=c_cell,
                c_cool=c_cool,
                ua_amb=ua_amb,
                eig=eig,
                r_int_ref_ohm=r_int_ref_ohm,
                ea_resistance_j_per_mol=ea_resistance_j_per_mol,
                k_soc_lo=k_soc_lo,
                k_soc_hi=k_soc_hi,
                n_series_cells=n_series_cells,
                du_dt_base=du_dt_base,
                du_dt_slope=du_dt_slope,
                du_dt_cell_override=du_dt_cell_override,
                n_substeps=n1,
                coeffs_override=_build_etd4rk_coeffs(eig, dt1 / n1),
            )
            tc_e, tk_e, tc_a2, tk_a2, qj2, qe2, qa2, res2 = _integrate_two_node_etd4rk(
                t_cell_0=tc_m,
                t_cool_0=tk_m,
                t_ambient_c=t_ambient_c,
                dt_hours=dt2,
                i_charge_a=i_charge_a,
                soc_0=knot_soc,
                soc_rate_per_h=soc_rate_per_h,
                q_solar_kw=q_solar_kw,
                q_cool_kw=q_cool_kw,
                q_heat_kw=q_heat_kw,
                c_cell=c_cell,
                c_cool=c_cool,
                ua_amb=ua_amb,
                eig=eig,
                r_int_ref_ohm=r_int_ref_ohm,
                ea_resistance_j_per_mol=ea_resistance_j_per_mol,
                k_soc_lo=k_soc_lo,
                k_soc_hi=k_soc_hi,
                n_series_cells=n_series_cells,
                du_dt_base=du_dt_base,
                du_dt_slope=du_dt_slope,
                du_dt_cell_override=du_dt_cell_override,
                n_substeps=n2,
                coeffs_override=_build_etd4rk_coeffs(eig, dt2 / n2),
            )
            w1 = dt1 / dt_hours
            w2 = dt2 / dt_hours
            return (
                tc_e,
                tk_e,
                w1 * tc_a1 + w2 * tc_a2,
                w1 * tk_a1 + w2 * tk_a2,
                w1 * qj1 + w2 * qj2,
                w1 * qe1 + w2 * qe2,
                w1 * qa1 + w2 * qa2,
                res1 + res2,
            )

    h = dt_hours / n_substeps
    cf = (
        coeffs_override if coeffs_override is not None else _build_etd4rk_coeffs(eig, h)
    )

    y1_0 = eig.vi11 * t_cell_0 + eig.vi12 * t_cool_0
    y2_0 = eig.vi21 * t_cell_0 + eig.vi22 * t_cool_0
    y1 = y1_0
    y2 = y2_0
    g1_const = eig.vi12 * b_cool
    g2_const = eig.vi22 * b_cool
    inv_c_cell = 1.0 / c_cell

    y1_simpson_terms: list[float] = []
    y2_simpson_terms: list[float] = []
    qj_int_terms: list[float] = []
    qe_int_terms: list[float] = []

    def _stage_eval(
        yy1: float, yy2: float, soc_val: float
    ) -> tuple[float, float, float, float]:
        tc = eig.v11 * yy1 + eig.v12 * yy2
        qj, qe, qt, _, _ = _eval_cell_heat_kw(
            t_cell_c=tc,
            soc=soc_val,
            i_charge_a=i_charge_a,
            r_int_ref_ohm=r_int_ref_ohm,
            ea_resistance_j_per_mol=ea_resistance_j_per_mol,
            k_soc_lo=k_soc_lo,
            k_soc_hi=k_soc_hi,
            n_series_cells=n_series_cells,
            du_dt_base=du_dt_base,
            du_dt_slope=du_dt_slope,
            du_dt_cell_override=du_dt_cell_override,
        )
        n_cell = qt * inv_c_cell
        g1 = eig.vi11 * n_cell + g1_const
        g2 = eig.vi21 * n_cell + g2_const
        return (qj, qe, g1, g2)

    t_local = 0.0
    for _ in range(n_substeps):
        soc_a = soc_0 + soc_rate_per_h * t_local
        soc_m = soc_0 + soc_rate_per_h * (t_local + 0.5 * h)
        soc_b = soc_0 + soc_rate_per_h * (t_local + h)

        y1_start = y1
        y2_start = y2
        qj0, qe0, g1_0, g2_0 = _stage_eval(y1, y2, soc_a)

        a1 = cf.e1_half * y1 + cf.f1_half * g1_0
        a2 = cf.e2_half * y2 + cf.f2_half * g2_0
        qja, qea, g1_a, g2_a = _stage_eval(a1, a2, soc_m)

        b1 = cf.e1_half * y1 + cf.f1_half * g1_a
        b2 = cf.e2_half * y2 + cf.f2_half * g2_a
        qjb, qeb, g1_b, g2_b = _stage_eval(b1, b2, soc_m)

        c1 = cf.e1_half * a1 + cf.f1_half * (2.0 * g1_b - g1_0)
        c2 = cf.e2_half * a2 + cf.f2_half * (2.0 * g2_b - g2_0)
        qjc, qec, g1_c, g2_c = _stage_eval(c1, c2, soc_b)

        y1 = cf.e1 * y1 + cf.w0_1 * g1_0 + cf.wm_1 * (g1_a + g1_b) + cf.wc_1 * g1_c
        y2 = cf.e2 * y2 + cf.w0_2 * g2_0 + cf.wm_2 * (g2_a + g2_b) + cf.wc_2 * g2_c
        t_local += h

        # 4th-order Simpson quadrature over the substep
        y1_simpson_terms.append((h / 6.0) * (y1_start + 2.0 * (a1 + b1) + y1))
        y2_simpson_terms.append((h / 6.0) * (y2_start + 2.0 * (a2 + b2) + y2))
        qj_int_terms.append((h / 6.0) * (qj0 + 2.0 * (qja + qjb) + qjc))
        qe_int_terms.append((h / 6.0) * (qe0 + 2.0 * (qea + qeb) + qec))

    t_cell_end = eig.v11 * y1 + eig.v12 * y2
    t_cool_end = eig.v21 * y1 + eig.v22 * y2
    qj_int = math.fsum(qj_int_terms)
    qe_int = math.fsum(qe_int_terms)
    qt_int = qj_int + qe_int
    qj_avg = qj_int / dt_hours
    qe_avg = qe_int / dt_hours

    # Exact ODE conservation identity for modal time-averages:
    # int_0^dt y_i(s) ds = (y_i(dt) - y_i(0) - int_0^dt g_i(s) ds) / lam_i
    g1_int = dt_hours * g1_const + eig.vi11 * (qt_int * inv_c_cell)
    g2_int = dt_hours * g2_const + eig.vi21 * (qt_int * inv_c_cell)
    if abs(eig.lam1 * dt_hours) > 1e-4:
        y1_avg = ((y1 - y1_0) - g1_int) / (eig.lam1 * dt_hours)
    else:
        y1_avg = math.fsum(y1_simpson_terms) / dt_hours
    if abs(eig.lam2 * dt_hours) > 1e-4:
        y2_avg = ((y2 - y2_0) - g2_int) / (eig.lam2 * dt_hours)
    else:
        y2_avg = math.fsum(y2_simpson_terms) / dt_hours

    t_cell_avg = eig.v11 * y1_avg + eig.v12 * y2_avg
    t_cool_avg = eig.v21 * y1_avg + eig.v22 * y2_avg
    q_amb_avg = ua_amb * (t_ambient_c - t_cool_avg)
    d_stored = c_cell * (t_cell_end - t_cell_0) + c_cool * (t_cool_end - t_cool_0)
    d_in = (qj_avg + qe_avg + q_solar_kw + q_amb_avg - q_cool_kw + q_heat_kw) * dt_hours
    return (
        t_cell_end,
        t_cool_end,
        t_cell_avg,
        t_cool_avg,
        qj_avg,
        qe_avg,
        q_amb_avg,
        d_stored - d_in,
    )


def _solar_gain_kw_from_irradiance(
    irradiance_w_m2: float,
    ua_amb_kw_per_k: float,
    solar_gain_coeff_kw_per_wm2: float | None,
) -> float:
    if solar_gain_coeff_kw_per_wm2 is not None:
        return solar_gain_coeff_kw_per_wm2 * irradiance_w_m2
    # ASHRAE sol-air heat gain: UA_amb * (alpha * f_exp / h_out) * G_sol
    coeff = (
        ua_amb_kw_per_k
        * _DEFAULT_SOLAR_ABSORPTANCE
        * _DEFAULT_SOLAR_EXPOSED_FRACTION
        / _DEFAULT_EXT_CONVECTION_W_M2K
    )
    return coeff * irradiance_w_m2


def step_two_node_electro_thermal_ode(params: Mapping[str, Any]) -> dict[str, float]:
    """Integrate the coupled 2-node (cell-core + coolant/air) electro-thermal ODE.

    ODE (time in hours, C in kWh/K, UA in kW/K, Q in kW):
        C_cell * dT_cell/dt = Q_gen(T_cell, SoC(t), I) - UA_cc * (T_cell - T_cool)
        C_cool * dT_cool/dt = UA_cc * (T_cell - T_cool) + UA_amb * (T_amb - T_cool)
                              + Q_solar - Q_cool + Q_heat

    Args:
        params: Dict with ``t_cell_c``, ``t_cool_c``, ``t_ambient_c``, ``dt_hours``,
            optional ``bess_dc_power_kw`` (default 0.0, positive=discharge),
            ``soc`` (default 0.5), ``soc_rate_per_h`` (default 0.0),
            ``solar_irradiance_w_m2`` (default 0.0), ``q_cool_kw`` (default 0.0),
            ``q_heat_kw`` (default 0.0), ``chemistry``, ``chemistry_overrides``,
            ``tms_architecture``, ``tms_overrides``, ``energy_capacity_kwh``,
            ``nominal_dc_voltage_v``, ``r_int_ref_ohm``, ``c_cell_kwh_per_k``,
            ``c_cool_kwh_per_k``, ``ua_cell_cool_kw_per_k``, ``ua_amb_kw_per_k``,
            ``solar_gain_coeff_kw_per_wm2``, ``entropic_coeff_v_per_k_cell``,
            ``n_substeps`` (default 64, auto-scaled for very high stiffness/C-rate).

    Returns:
        Dict with ``t_cell_end_c``, ``t_cool_end_c``, ``t_cell_avg_c``,
        ``t_cool_avg_c``, ``joule_heat_avg_kw``, ``entropic_heat_avg_kw``,
        ``total_cell_heat_avg_kw``, ``solar_heat_kw``,
        ``ambient_heat_transfer_avg_kw``, ``energy_balance_residual_kwh``.
    """
    p = _require_mapping(params, "params")
    t_cell_0 = _require_finite_float(
        p["t_cell_c"],
        "t_cell_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_cool_0 = _require_finite_float(
        p["t_cool_c"],
        "t_cool_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_amb = _require_finite_float(
        p["t_ambient_c"],
        "t_ambient_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    dt_hours = _require_finite_float(
        p["dt_hours"], "dt_hours", min_value=0.0, min_inclusive=False
    )
    p_dc_kw = _require_finite_float(p.get("bess_dc_power_kw", 0.0), "bess_dc_power_kw")
    soc_0 = _require_finite_float(
        p.get("soc", _DEFAULT_INITIAL_SOC), "soc", min_value=0.0, max_value=1.0
    )
    soc_rate = _require_finite_float(p.get("soc_rate_per_h", 0.0), "soc_rate_per_h")
    g_sol = _require_finite_float(
        p.get("solar_irradiance_w_m2", 0.0), "solar_irradiance_w_m2", min_value=0.0
    )
    q_cool = _require_finite_float(p.get("q_cool_kw", 0.0), "q_cool_kw", min_value=0.0)
    q_heat = _require_finite_float(p.get("q_heat_kw", 0.0), "q_heat_kw", min_value=0.0)

    chem = get_chemistry_preset(p.get("chemistry", "lfp"), p.get("chemistry_overrides"))
    tms = get_tms_architecture_preset(
        p.get("tms_architecture", "liquid_cooled"), p.get("tms_overrides")
    )
    energy_kwh = _require_finite_float(
        p.get("energy_capacity_kwh", _DEFAULT_ENERGY_CAPACITY_KWH),
        "energy_capacity_kwh",
        min_value=0.0,
        min_inclusive=False,
    )
    mwh = energy_kwh / 1000.0
    v_nom = _require_finite_float(
        p.get("nominal_dc_voltage_v", _DEFAULT_NOMINAL_DC_VOLTAGE_V),
        "nominal_dc_voltage_v",
        min_value=0.0,
        min_inclusive=False,
    )
    c_cell = _require_finite_float(
        p.get("c_cell_kwh_per_k", chem["c_cell_kwh_per_k_per_mwh"] * mwh),
        "c_cell_kwh_per_k",
        min_value=0.0,
        min_inclusive=False,
    )
    c_cool = _require_finite_float(
        p.get("c_cool_kwh_per_k", tms["c_cool_kwh_per_k_per_mwh"] * mwh),
        "c_cool_kwh_per_k",
        min_value=0.0,
        min_inclusive=False,
    )
    ua_cc = _require_finite_float(
        p.get("ua_cell_cool_kw_per_k", tms["ua_cell_cool_kw_per_k_per_mwh"] * mwh),
        "ua_cell_cool_kw_per_k",
        min_value=0.0,
    )
    ua_amb = _require_finite_float(
        p.get("ua_amb_kw_per_k", tms["ua_amb_kw_per_k_per_mwh"] * mwh),
        "ua_amb_kw_per_k",
        min_value=0.0,
    )

    if "r_int_ref_ohm" in p and p["r_int_ref_ohm"] is not None:
        r_ref = _require_finite_float(
            p["r_int_ref_ohm"], "r_int_ref_ohm", min_value=0.0
        )
    else:
        r_ref = _default_r_int_ref_ohm(chem["r_norm_25c"], energy_kwh, v_nom)

    sol_coeff: float | None = None
    if (
        "solar_gain_coeff_kw_per_wm2" in p
        and p["solar_gain_coeff_kw_per_wm2"] is not None
    ):
        sol_coeff = _require_finite_float(
            p["solar_gain_coeff_kw_per_wm2"],
            "solar_gain_coeff_kw_per_wm2",
            min_value=0.0,
        )
    q_solar = _solar_gain_kw_from_irradiance(g_sol, ua_amb, sol_coeff)

    du_override: float | None = None
    if (
        "entropic_coeff_v_per_k_cell" in p
        and p["entropic_coeff_v_per_k_cell"] is not None
    ):
        du_override = _require_finite_float(
            p["entropic_coeff_v_per_k_cell"], "entropic_coeff_v_per_k_cell"
        )

    eig = _build_two_node_eigen(c_cell, c_cool, ua_cc, ua_amb)
    if "n_substeps" in p and p["n_substeps"] is not None:
        n_substeps = _require_positive_int(p["n_substeps"], "n_substeps")
    else:
        # Resolve both stiff fast-mode dynamics and high-C-rate nonlinear coupling to < 1e-7 C
        stiff_req = math.ceil(min(40.0, abs(eig.lam1) * dt_hours) * 8.0)
        c_rate_est = abs(p_dc_kw) / energy_kwh
        c_rate_req = math.ceil(64.0 * max(1.0, c_rate_est * math.sqrt(dt_hours)))
        n_substeps = min(512, max(64, stiff_req, c_rate_req))
    i_charge_a = -(p_dc_kw * 1000.0) / v_nom
    n_series = v_nom / chem["nominal_cell_voltage_v"]

    tc_end, tk_end, tc_avg, tk_avg, qj_avg, qe_avg, q_amb_avg, res_kwh = (
        _integrate_two_node_etd4rk(
            t_cell_0=t_cell_0,
            t_cool_0=t_cool_0,
            t_ambient_c=t_amb,
            dt_hours=dt_hours,
            i_charge_a=i_charge_a,
            soc_0=soc_0,
            soc_rate_per_h=soc_rate,
            q_solar_kw=q_solar,
            q_cool_kw=q_cool,
            q_heat_kw=q_heat,
            c_cell=c_cell,
            c_cool=c_cool,
            ua_amb=ua_amb,
            eig=eig,
            r_int_ref_ohm=r_ref,
            ea_resistance_j_per_mol=chem["ea_resistance_j_per_mol"],
            k_soc_lo=chem["k_soc_lo"],
            k_soc_hi=chem["k_soc_hi"],
            n_series_cells=n_series,
            du_dt_base=chem["entropic_du_dt_base_v_per_k"],
            du_dt_slope=chem["entropic_du_dt_slope_v_per_k"],
            du_dt_cell_override=du_override,
            n_substeps=n_substeps,
        )
    )
    return {
        "t_cell_end_c": tc_end,
        "t_cool_end_c": tk_end,
        "t_cell_avg_c": tc_avg,
        "t_cool_avg_c": tk_avg,
        "joule_heat_avg_kw": qj_avg,
        "entropic_heat_avg_kw": qe_avg,
        "total_cell_heat_avg_kw": qj_avg + qe_avg,
        "solar_heat_kw": q_solar,
        "ambient_heat_transfer_avg_kw": q_amb_avg,
        "energy_balance_residual_kwh": res_kwh,
    }


# ---------------------------------------------------------------------------
# 4. Arrhenius Calendar & Cycle Degradation Physics
# ---------------------------------------------------------------------------
def _eval_calendar_rate(
    t_cell_c: float,
    soc: float,
    chem: Mapping[str, float],
) -> float:
    t_k = max(1.0, t_cell_c + _KELVIN_OFFSET)
    f_soc = math.exp(chem["soc_stress_coeff"] * (min(1.0, max(0.0, soc)) - 0.5))
    arrh = math.exp(-chem["ea_cal_j_per_mol"] / (_GAS_CONSTANT_J_PER_MOL_K * t_k))
    return chem["a_cal_per_hour_z"] * f_soc * arrh


def _eval_cycle_fade_and_deriv(
    t_cell_c: float,
    fec_increment: float,
    c_rate: float,
    is_charging: bool,
    chem: Mapping[str, float],
) -> tuple[float, float, float]:
    """Return (cycle_fade_inc, d_cycle_fade_dT, plating_multiplier)."""
    if fec_increment <= 0.0:
        return (0.0, 0.0, 1.0)
    t_k = max(1.0, t_cell_c + _KELVIN_OFFSET)
    ea_eff = max(0.0, chem["ea_cyc_j_per_mol"] - chem["alpha_c_j_per_mol"] * c_rate)
    arrh = math.exp(-ea_eff / (_GAS_CONSTANT_J_PER_MOL_K * t_k))
    base_fade = chem["b_cyc_per_fec"] * arrh * fec_increment
    d_base_dt = base_fade * (ea_eff / (_GAS_CONSTANT_J_PER_MOL_K * t_k * t_k))

    plating_mult = 1.0
    d_mult_dt = 0.0
    if is_charging and t_cell_c < chem["t_plating_threshold_c"]:
        deficit = chem["t_plating_threshold_c"] - t_cell_c
        plating_mult = 1.0 + chem["k_plating_per_c2"] * deficit * deficit
        d_mult_dt = -2.0 * chem["k_plating_per_c2"] * deficit

    cyc_fade = base_fade * plating_mult
    d_cyc_dt = d_base_dt * plating_mult + base_fade * d_mult_dt
    return (cyc_fade, d_cyc_dt, plating_mult)


def calculate_arrhenius_degradation_step(params: Mapping[str, Any]) -> dict[str, float]:
    """Calculate single-step Arrhenius calendar & cycle fade and monetized cost.

    Calendar fade uses exact time-step-invariant equivalent-time integration:
        Q_cal_new = (Q_cal_prior^(1/z) + k_cal(T, SoC)^(1/z) * dt)^z

    Args:
        params: Dict with ``t_cell_c`` (°C), ``soc`` ([0, 1]), ``dt_hours`` (> 0),
            optional ``fec_increment`` (>= 0, full-equivalent cycles in step),
            ``c_rate`` (>= 0), ``is_charging`` (bool, default False),
            ``prior_calendar_fade`` (>= 0, default 0.0), ``chemistry``,
            ``chemistry_overrides``, ``energy_capacity_kwh``,
            ``replacement_cost_eur_per_kwh``, ``eol_soh_fraction`` (default 0.80).

    Returns:
        Dict with ``calendar_fade_increment``, ``cycle_fade_increment``,
        ``total_fade_increment``, ``new_calendar_fade``, ``plating_multiplier``,
        ``degradation_cost_eur``, ``d_degradation_cost_eur_per_c``.
    """
    p = _require_mapping(params, "params")
    t_cell = _require_finite_float(
        p["t_cell_c"],
        "t_cell_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    soc = _require_finite_float(p["soc"], "soc", min_value=0.0, max_value=1.0)
    dt_hours = _require_finite_float(
        p["dt_hours"], "dt_hours", min_value=0.0, min_inclusive=False
    )
    fec = _require_finite_float(
        p.get("fec_increment", 0.0), "fec_increment", min_value=0.0
    )
    c_rate = _require_finite_float(p.get("c_rate", 0.0), "c_rate", min_value=0.0)
    is_charging = _require_bool(p.get("is_charging", False), "is_charging")
    prior_cal = _require_finite_float(
        p.get("prior_calendar_fade", 0.0), "prior_calendar_fade", min_value=0.0
    )

    chem = get_chemistry_preset(p.get("chemistry", "lfp"), p.get("chemistry_overrides"))
    energy_kwh = _require_finite_float(
        p.get("energy_capacity_kwh", _DEFAULT_ENERGY_CAPACITY_KWH),
        "energy_capacity_kwh",
        min_value=0.0,
        min_inclusive=False,
    )
    repl_eur_kwh = _require_finite_float(
        p.get("replacement_cost_eur_per_kwh", chem["replacement_cost_eur_per_kwh"]),
        "replacement_cost_eur_per_kwh",
        min_value=0.0,
    )
    eol_soh = _require_finite_float(
        p.get("eol_soh_fraction", _DEFAULT_EOL_SOH_FRACTION),
        "eol_soh_fraction",
        min_value=0.0,
        min_inclusive=False,
        max_value=1.0,
        max_inclusive=False,
    )
    eur_per_fade = (energy_kwh * repl_eur_kwh) / (1.0 - eol_soh)

    z = chem["z_cal"]
    inv_z = 1.0 / z
    k_cal = _eval_calendar_rate(t_cell, soc, chem)
    s_prior = prior_cal**inv_z if prior_cal > 0.0 else 0.0
    k_pow = k_cal**inv_z if k_cal > 0.0 else 0.0
    s_new = s_prior + k_pow * dt_hours
    new_cal = s_new**z if s_new > 0.0 else 0.0
    cal_inc = max(0.0, new_cal - prior_cal)

    t_k = max(1.0, t_cell + _KELVIN_OFFSET)
    if s_new > 0.0 and k_pow > 0.0:
        d_cal_dt = (
            (s_new ** (z - 1.0))
            * k_pow
            * dt_hours
            * (chem["ea_cal_j_per_mol"] / (_GAS_CONSTANT_J_PER_MOL_K * t_k * t_k))
        )
    else:
        d_cal_dt = 0.0

    cyc_inc, d_cyc_dt, plating_mult = _eval_cycle_fade_and_deriv(
        t_cell, fec, c_rate, is_charging, chem
    )
    total_inc = cal_inc + cyc_inc
    return {
        "calendar_fade_increment": cal_inc,
        "cycle_fade_increment": cyc_inc,
        "total_fade_increment": total_inc,
        "new_calendar_fade": new_cal,
        "plating_multiplier": plating_mult,
        "degradation_cost_eur": total_inc * eur_per_fade,
        "d_degradation_cost_eur_per_c": (d_cal_dt + d_cyc_dt) * eur_per_fade,
    }


# ---------------------------------------------------------------------------
# 5. Exact O(T log T) Two-Heap Slope Trick Thermal-Mass Pre-Cooling DP
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ThermalHullVertex:
    du: float  # Temperature change beta * (q_heat - q_cool) in K
    cost: float  # Step TMS control electricity cost in EUR
    q_cool_kw: float
    q_heat_kw: float


@dataclass(frozen=True)
class _ThermalStepHull:
    vertices: tuple[_ThermalHullVertex, ...]
    slopes: tuple[float, ...]  # EUR / K, strictly increasing
    widths: tuple[float, ...]  # K, strictly positive
    du_min: float
    du_max: float
    beta_k_per_kw: float
    non_negative_price: bool


def _build_thermal_step_hull(
    *,
    price_eur_per_kwh: float,
    dt_hours: float,
    beta_k_per_kw: float,
    q_cool_max_kw: float,
    q_heat_max_kw: float,
    cop_cool: float,
    cop_heat: float,
) -> _ThermalStepHull:
    """Construct exact lower convex hull of TMS step cost over [0, Q_c] x [0, Q_h].

    Handles positive, zero, and negative electricity tariffs identically to an LP.
    """
    c_cool = (price_eur_per_kwh / cop_cool) * dt_hours
    c_heat = (price_eur_per_kwh / cop_heat) * dt_hours
    non_negative_price = c_cool >= 0.0 and c_heat >= 0.0

    corners = (
        (0.0, 0.0),
        (q_cool_max_kw, 0.0),
        (0.0, q_heat_max_kw),
        (q_cool_max_kw, q_heat_max_kw),
    )
    pts: list[_ThermalHullVertex] = [
        _ThermalHullVertex(
            du=beta_k_per_kw * (qh - qc),
            cost=c_cool * qc + c_heat * qh,
            q_cool_kw=qc,
            q_heat_kw=qh,
        )
        for qc, qh in corners
    ]
    pts.sort(key=lambda v: (v.du, v.cost))
    du_span = max(1.0, pts[-1].du - pts[0].du)
    du_tol = _HULL_EPS * du_span

    dedup: list[_ThermalHullVertex] = []
    for pt in pts:
        if dedup and abs(pt.du - dedup[-1].du) <= du_tol:
            if pt.cost < dedup[-1].cost:
                dedup[-1] = pt
        else:
            dedup.append(pt)

    hull: list[_ThermalHullVertex] = []
    for pt in dedup:
        while len(hull) >= 2:
            a = hull[-2]
            b = hull[-1]
            slope_ab = (b.cost - a.cost) / (b.du - a.du)
            slope_bc = (pt.cost - b.cost) / (pt.du - b.du)
            s_scale = max(1.0, abs(slope_ab), abs(slope_bc))
            if slope_bc <= slope_ab + _HULL_EPS * s_scale:
                hull.pop()
            else:
                break
        hull.append(pt)

    slopes: list[float] = []
    widths: list[float] = []
    for idx in range(len(hull) - 1):
        w = hull[idx + 1].du - hull[idx].du
        s = (hull[idx + 1].cost - hull[idx].cost) / w
        widths.append(w)
        slopes.append(s)

    return _ThermalStepHull(
        vertices=tuple(hull),
        slopes=tuple(slopes),
        widths=tuple(widths),
        du_min=hull[0].du,
        du_max=hull[-1].du,
        beta_k_per_kw=beta_k_per_kw,
        non_negative_price=non_negative_price,
    )


def _hull_optimal_du_interval(
    hull: _ThermalStepHull, lam: float
) -> tuple[float, float]:
    """Return [du_lo, du_hi] solving max_du (lam * du - cost(du))."""
    if not hull.slopes:
        return (hull.du_min, hull.du_max)
    verts = hull.vertices
    slopes = hull.slopes
    lo = verts[0].du
    hi = verts[0].du
    for idx, s in enumerate(slopes):
        tol = _KKT_REL_TOL * max(1.0, abs(s), abs(lam))
        if lam > s + tol:
            lo = verts[idx + 1].du
            hi = verts[idx + 1].du
        elif abs(lam - s) <= tol:
            hi = verts[idx + 1].du
        else:
            break
    return (lo, hi)


def _hull_interpolate_controls(
    hull: _ThermalStepHull, du: float
) -> tuple[float, float]:
    """Recover optimal (q_cool_kw, q_heat_kw) on the hull for realized delta-T du."""
    verts = hull.vertices
    if hull.non_negative_price and hull.beta_k_per_kw > 0.0:
        du_clamped = min(hull.du_max, max(hull.du_min, du))
        if du_clamped < 0.0:
            return (min(verts[0].q_cool_kw, -du_clamped / hull.beta_k_per_kw), 0.0)
        if du_clamped > 0.0:
            return (0.0, min(verts[-1].q_heat_kw, du_clamped / hull.beta_k_per_kw))
        return (0.0, 0.0)
    if len(verts) == 1 or du <= verts[0].du:
        return (verts[0].q_cool_kw, verts[0].q_heat_kw)
    if du >= verts[-1].du:
        return (verts[-1].q_cool_kw, verts[-1].q_heat_kw)
    for idx in range(len(verts) - 1):
        v0 = verts[idx]
        v1 = verts[idx + 1]
        if du <= v1.du:
            span = v1.du - v0.du
            frac = (du - v0.du) / span if span > 0.0 else 0.0
            frac = min(1.0, max(0.0, frac))
            qc = v0.q_cool_kw + frac * (v1.q_cool_kw - v0.q_cool_kw)
            qh = v0.q_heat_kw + frac * (v1.q_heat_kw - v0.q_heat_kw)
            return (max(0.0, qc), max(0.0, qh))
    return (verts[-1].q_cool_kw, verts[-1].q_heat_kw)


class _ThermalSlopeTrickDEPQ:
    """Two-heap lazy-deletion DEPQ with O(1) decay scaling & Arrhenius slope offset."""

    __slots__ = (
        "_min_heap",
        "_max_heap",
        "_live_width",
        "_stored_slope",
        "width_scale",
        "slope_scale",
        "slope_offset",
    )

    def __init__(self) -> None:
        self._min_heap: list[tuple[float, int]] = []
        self._max_heap: list[tuple[float, int]] = []
        self._live_width: list[float] = []
        self._stored_slope: list[float] = []
        self.width_scale: float = 1.0
        self.slope_scale: float = 1.0
        self.slope_offset: float = 0.0

    def apply_retention(self, gamma: float) -> None:
        """Apply T' = gamma * T: widths *= gamma, slopes /= gamma in O(1)."""
        if gamma == 1.0:
            return
        self.width_scale *= gamma
        self.slope_scale /= gamma
        self.slope_offset /= gamma
        if (
            self.width_scale < _SCALE_RENORM_LOW
            or self.slope_scale > _SCALE_RENORM_HIGH
            or abs(self.slope_offset) > _SCALE_RENORM_HIGH
        ):
            self._renormalize()

    def add_linear_holding(self, h_eur_per_c: float) -> None:
        """Add linear state holding cost h * T to V(T) in O(1)."""
        if h_eur_per_c == 0.0:
            return
        self.slope_offset += h_eur_per_c
        if abs(self.slope_offset) > _SCALE_RENORM_HIGH:
            self._renormalize()

    def _renormalize(self) -> None:
        """Materialize lazy scale & offset and compact dead segments."""
        w_scale = self.width_scale
        s_scale = self.slope_scale
        s_off = self.slope_offset
        new_live: list[float] = []
        new_stored: list[float] = []
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        live_w = self._live_width
        stored_s = self._stored_slope
        for seg_id in range(len(live_w)):
            w = live_w[seg_id]
            if w <= 0.0:
                continue
            nw = w * w_scale
            if nw <= 0.0:
                continue
            ns = stored_s[seg_id] * s_scale + s_off
            if not math.isfinite(ns) or abs(ns) > _MAX_FINITE_SLOPE:
                if nw <= _SUBNORMAL_WIDTH_TOL or math.isnan(ns):
                    continue
                ns = math.copysign(_MAX_FINITE_SLOPE, ns)
            new_id = len(new_live)
            new_live.append(nw)
            new_stored.append(ns)
            new_min.append((ns, new_id))
            new_max.append((-ns, new_id))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        self._live_width = new_live
        self._stored_slope = new_stored
        self._min_heap = new_min
        self._max_heap = new_max
        self.width_scale = 1.0
        self.slope_scale = 1.0
        self.slope_offset = 0.0

    def push(self, real_slope: float, real_width: float) -> None:
        """Insert a slope segment (real_slope, real_width > 0) in O(log N)."""
        if real_width <= 0.0:
            return
        if self.slope_offset != 0.0 and abs(self.slope_offset) > 1e3 * max(
            1.0, abs(real_slope)
        ):
            self._renormalize()
        seg_id = len(self._live_width)
        s_stored = (real_slope - self.slope_offset) / self.slope_scale
        w_stored = real_width / self.width_scale
        self._live_width.append(w_stored)
        self._stored_slope.append(s_stored)
        heapq.heappush(self._min_heap, (s_stored, seg_id))
        heapq.heappush(self._max_heap, (-s_stored, seg_id))

    def trim_left(self, real_amount: float) -> float:
        """Trim real_amount from smallest-slope segments; return last trimmed real slope."""
        need = real_amount / self.width_scale
        last_slope = -math.inf
        min_heap = self._min_heap
        live_w = self._live_width
        s_scale = self.slope_scale
        s_off = self.slope_offset
        while need > 0.0 and min_heap:
            s_stored, seg_id = min_heap[0]
            w = live_w[seg_id]
            if w <= 0.0:
                heapq.heappop(min_heap)
                continue
            last_slope = s_stored * s_scale + s_off
            if w <= need:
                need -= w
                live_w[seg_id] = 0.0
                heapq.heappop(min_heap)
            else:
                live_w[seg_id] = w - need
                need = 0.0
        return last_slope

    def trim_right(self, real_amount: float) -> float:
        """Trim real_amount from largest-slope segments; return last trimmed real slope."""
        need = real_amount / self.width_scale
        last_slope = math.inf
        max_heap = self._max_heap
        live_w = self._live_width
        s_scale = self.slope_scale
        s_off = self.slope_offset
        while need > 0.0 and max_heap:
            neg_s_stored, seg_id = max_heap[0]
            w = live_w[seg_id]
            if w <= 0.0:
                heapq.heappop(max_heap)
                continue
            last_slope = (-neg_s_stored) * s_scale + s_off
            if w <= need:
                need -= w
                live_w[seg_id] = 0.0
                heapq.heappop(max_heap)
            else:
                live_w[seg_id] = w - need
                need = 0.0
        return last_slope

    def subgradient_at(self, dom_lo: float, target_t: float) -> float:
        """Return a valid subgradient in dV(target_t) by draining min_heap."""
        pos = dom_lo
        last_slope: float | None = None
        min_heap = self._min_heap
        live_w = self._live_width
        w_scale = self.width_scale
        s_scale = self.slope_scale
        s_off = self.slope_offset
        while min_heap:
            s_stored, seg_id = heapq.heappop(min_heap)
            w_stored = live_w[seg_id]
            if w_stored <= 0.0:
                continue
            live_w[seg_id] = 0.0
            real_slope = s_stored * s_scale + s_off
            real_width = w_stored * w_scale
            if target_t <= pos + real_width:
                return real_slope
            pos += real_width
            last_slope = real_slope
        return last_slope if last_slope is not None else 0.0


def _solve_precooling_dp_exact(
    *,
    prices_eur_per_mwh: Sequence[float],
    t_ambient_c: Sequence[float],
    dt_hours: Sequence[float],
    c_thermal_kwh_per_k: float,
    ua_amb_kw_per_k: float,
    t_init_c: float,
    t_min_c: Sequence[float],
    t_max_c: Sequence[float],
    q_cool_max_kw: Sequence[float],
    q_heat_max_kw: Sequence[float],
    cop_cool: Sequence[float],
    cop_heat: Sequence[float],
    q_internal_kw: Sequence[float],
    arrhenius_holding_cost_eur_per_c: Sequence[float],
    t_ref_c: float,
    base_aux_kw: Sequence[float],
    terminal_mode: str,
) -> dict[str, Any]:
    """Solve container thermal-mass pre-cooling LP to global optimality in O(T log T)."""
    n_steps = len(prices_eur_per_mwh)
    decay_rate = ua_amb_kw_per_k / c_thermal_kwh_per_k

    # Effective box bounds (incorporating terminal mode at last step if at_most_initial)
    lo_bounds = list(t_min_c)
    hi_bounds = list(t_max_c)
    for t in range(n_steps):
        if lo_bounds[t] > hi_bounds[t]:
            raise ValueError(
                f"t_min_c[{t}] ({lo_bounds[t]}) must be <= t_max_c[{t}] ({hi_bounds[t]})"
            )
    if terminal_mode == "at_most_initial":
        hi_bounds[n_steps - 1] = min(hi_bounds[n_steps - 1], t_init_c)
        if lo_bounds[n_steps - 1] > hi_bounds[n_steps - 1]:
            raise ValueError(
                f"Terminal constraint T_end <= {t_init_c} C conflicts with "
                f"t_min_c[{n_steps - 1}] = {lo_bounds[n_steps - 1]} C"
            )

    gammas: list[float] = [0.0] * n_steps
    decoupled: list[bool] = [False] * n_steps
    betas: list[float] = [0.0] * n_steps
    drifts: list[float] = [0.0] * n_steps
    hulls: list[_ThermalStepHull] = []
    lam_left: list[float] = [-math.inf] * n_steps
    lam_right: list[float] = [math.inf] * n_steps

    depq = _ThermalSlopeTrickDEPQ()
    dom_lo = t_init_c
    dom_hi = t_init_c

    # 1. Forward Bellman DP pass
    for t in range(n_steps):
        dt_t = dt_hours[t]
        z = -decay_rate * dt_t
        if z < -230.25850929940458:  # exp(z) < 1e-100: exact steady-state decoupling
            gamma_t = 0.0
            one_minus_gamma = 1.0
            beta_t = 1.0 / ua_amb_kw_per_k
            is_decoupled = True
        else:
            gamma_t, phi1_t, _, _ = _phi_functions(z)
            beta_t = (dt_t / c_thermal_kwh_per_k) * phi1_t
            # Exact (1 - gamma_t) via -expm1(z) avoids cancellation for small z
            one_minus_gamma = -math.expm1(z)
            is_decoupled = gamma_t <= _GAMMA_DECOUPLE_TOL
            if is_decoupled:
                gamma_t = 0.0

        drift_t = one_minus_gamma * t_ambient_c[t] + beta_t * q_internal_kw[t]

        gammas[t] = gamma_t
        decoupled[t] = is_decoupled
        betas[t] = beta_t
        drifts[t] = drift_t

        if is_decoupled:
            # T_t is independent of T_{t-1}: minimize V_{t-1} (constant) & reset DEPQ
            depq = _ThermalSlopeTrickDEPQ()
            dom_lo = drift_t
            dom_hi = drift_t
        else:
            depq.apply_retention(gamma_t)
            dom_lo = gamma_t * dom_lo + drift_t
            dom_hi = gamma_t * dom_hi + drift_t

        hull = _build_thermal_step_hull(
            price_eur_per_kwh=prices_eur_per_mwh[t] / 1000.0,
            dt_hours=dt_t,
            beta_k_per_kw=beta_t,
            q_cool_max_kw=q_cool_max_kw[t],
            q_heat_max_kw=q_heat_max_kw[t],
            cop_cool=cop_cool[t],
            cop_heat=cop_heat[t],
        )
        hulls.append(hull)

        for slope, width in zip(hull.slopes, hull.widths, strict=True):
            depq.push(slope, width)
        dom_lo += hull.du_min
        dom_hi += hull.du_max

        # Add linear Arrhenius thermal-degradation holding cost h_t * T_t
        depq.add_linear_holding(arrhenius_holding_cost_eur_per_c[t])

        lo_t = lo_bounds[t]
        hi_t = hi_bounds[t]
        t_scale = max(1.0, hi_t - lo_t, abs(lo_t), abs(hi_t))
        if dom_lo > hi_t + _FEAS_TOL * t_scale or dom_hi < lo_t - _FEAS_TOL * t_scale:
            raise ValueError(
                f"Thermal pre-cooling schedule infeasible at step {t}: "
                f"reachable [{dom_lo:.4f}, {dom_hi:.4f}] C outside "
                f"[{lo_t:.4f}, {hi_t:.4f}] C"
            )

        if dom_lo < lo_t:
            lam_left[t] = depq.trim_left(lo_t - dom_lo)
            dom_lo = lo_t
        if dom_hi > hi_t:
            lam_right[t] = depq.trim_right(dom_hi - hi_t)
            dom_hi = hi_t
        if dom_lo > dom_hi:
            mid = min(hi_t, max(lo_t, 0.5 * (dom_lo + dom_hi)))
            dom_lo = mid
            dom_hi = mid

    # 2. Terminal shadow value mu_{T-1}
    if terminal_mode == "equal_initial":
        t_scale = max(
            1.0, abs(t_init_c), hi_bounds[n_steps - 1] - lo_bounds[n_steps - 1]
        )
        if (
            t_init_c < dom_lo - _FEAS_TOL * t_scale
            or t_init_c > dom_hi + _FEAS_TOL * t_scale
        ):
            raise ValueError(
                f"Terminal constraint T_end == {t_init_c} C infeasible; "
                f"reachable terminal range is [{dom_lo:.4f}, {dom_hi:.4f}] C"
            )
        mu_next = depq.subgradient_at(dom_lo, min(dom_hi, max(dom_lo, t_init_c)))
    else:
        mu_next = 0.0

    # 3. Backward dual shadow-price pass (O(T))
    mu_opt: list[float] = [0.0] * n_steps
    lam_bar_opt: list[float] = [0.0] * n_steps
    lam_opt: list[float] = [0.0] * n_steps
    for t in range(n_steps - 1, -1, -1):
        mu_t = mu_next
        mu_opt[t] = mu_t
        lam_bar_t = min(lam_right[t], max(lam_left[t], mu_t))
        lam_bar_opt[t] = lam_bar_t
        lam_t = lam_bar_t - arrhenius_holding_cost_eur_per_c[t]
        lam_opt[t] = lam_t
        mu_next = 0.0 if decoupled[t] else gammas[t] * lam_t

    # 4. Forward KKT reachability pass (O(T))
    f_bounds: list[float] = [0.0] * n_steps
    g_bounds: list[float] = [0.0] * n_steps
    du_lo_list: list[float] = [0.0] * n_steps
    du_hi_list: list[float] = [0.0] * n_steps

    prev_f = t_init_c
    prev_g = t_init_c
    for t in range(n_steps):
        du_lo, du_hi = _hull_optimal_du_interval(hulls[t], lam_opt[t])
        du_lo_list[t] = du_lo
        du_hi_list[t] = du_hi

        box_lo = lo_bounds[t]
        box_hi = hi_bounds[t]
        if t == n_steps - 1 and terminal_mode == "equal_initial":
            box_lo = t_init_c
            box_hi = t_init_c
        else:
            cs_tol = _KKT_REL_TOL * max(1.0, abs(mu_opt[t]), abs(lam_bar_opt[t]))
            if mu_opt[t] < lam_bar_opt[t] - cs_tol:
                box_hi = lo_bounds[t]
            elif mu_opt[t] > lam_bar_opt[t] + cs_tol:
                box_lo = hi_bounds[t]

        if decoupled[t]:
            ft = max(box_lo, drifts[t] + du_lo)
            gt = min(box_hi, drifts[t] + du_hi)
        else:
            ft = max(box_lo, gammas[t] * prev_f + drifts[t] + du_lo)
            gt = min(box_hi, gammas[t] * prev_g + drifts[t] + du_hi)
        if ft > gt:
            mid = min(box_hi, max(box_lo, 0.5 * (ft + gt)))
            ft = mid
            gt = mid
        f_bounds[t] = ft
        g_bounds[t] = gt
        prev_f = ft
        prev_g = gt

    # 5. Backward primal temperature recovery (O(T))
    t_opt: list[float] = [0.0] * n_steps
    if terminal_mode == "equal_initial":
        t_opt[n_steps - 1] = t_init_c
    else:
        t_opt[n_steps - 1] = f_bounds[n_steps - 1]

    for t in range(n_steps - 1, 0, -1):
        if decoupled[t]:
            # Step t imposes no coupling on T_{t-1}; prefix optimal state is f_bounds[t-1]
            t_opt[t - 1] = f_bounds[t - 1]
            continue
        t_curr = t_opt[t]
        req_lo = (t_curr - drifts[t] - du_hi_list[t]) / gammas[t]
        req_hi = (t_curr - drifts[t] - du_lo_list[t]) / gammas[t]
        lo_p = max(f_bounds[t - 1], req_lo)
        hi_p = min(g_bounds[t - 1], req_hi)
        if lo_p > hi_p:
            t_opt[t - 1] = min(
                g_bounds[t - 1], max(f_bounds[t - 1], 0.5 * (req_lo + req_hi))
            )
        else:
            t_opt[t - 1] = lo_p

    # 6. Disaggregate (q_cool, q_heat) controls & verify exact energy balance
    q_cool_out: list[float] = [0.0] * n_steps
    q_heat_out: list[float] = [0.0] * n_steps
    p_aux_out: list[float] = [0.0] * n_steps
    aux_kwh_terms: list[float] = [0.0] * n_steps
    aux_cost_terms: list[float] = [0.0] * n_steps
    hold_cost_terms: list[float] = [0.0] * n_steps

    max_bal_err = 0.0
    t_prev = t_init_c
    for t in range(n_steps):
        t_curr = t_opt[t]
        du_real = t_curr - gammas[t] * t_prev - drifts[t]
        qc, qh = _hull_interpolate_controls(hulls[t], du_real)
        qc = min(q_cool_max_kw[t], max(0.0, qc))
        qh = min(q_heat_max_kw[t], max(0.0, qh))
        q_cool_out[t] = qc
        q_heat_out[t] = qh

        t_check = gammas[t] * t_prev + drifts[t] + betas[t] * (qh - qc)
        max_bal_err = max(max_bal_err, abs(t_curr - t_check))

        p_aux_t = base_aux_kw[t] + qc / cop_cool[t] + qh / cop_heat[t]
        p_aux_out[t] = p_aux_t
        e_aux_t = p_aux_t * dt_hours[t]
        aux_kwh_terms[t] = e_aux_t
        aux_cost_terms[t] = e_aux_t * (prices_eur_per_mwh[t] / 1000.0)
        hold_cost_terms[t] = arrhenius_holding_cost_eur_per_c[t] * (t_curr - t_ref_c)
        t_prev = t_curr

    aux_energy_kwh = math.fsum(aux_kwh_terms)
    aux_cost_eur = math.fsum(aux_cost_terms)
    holding_cost_eur = math.fsum(hold_cost_terms)
    total_obj_eur = math.fsum((aux_cost_eur, holding_cost_eur))

    return {
        "t_opt_c": t_opt,
        "q_cool_kw": q_cool_out,
        "q_heat_kw": q_heat_out,
        "p_aux_kw": p_aux_out,
        "aux_energy_kwh": aux_energy_kwh,
        "aux_cost_eur": aux_cost_eur,
        "arrhenius_holding_cost_eur": holding_cost_eur,
        "total_objective_eur": total_obj_eur,
        "shadow_prices_eur_per_c": lam_opt,
        "max_thermal_balance_error_c": max_bal_err,
        "terminal_temperature_c": t_opt[n_steps - 1],
    }


def optimize_thermal_precooling_schedule(params: Mapping[str, Any]) -> dict[str, Any]:
    """Optimize BESS thermal-mass pre-cooling/heating schedule to exact LP optimality.

    Solves the multi-period container thermal-mass control LP in O(T log T) via
    a two-heap convex piecewise-linear Bellman DP (Slope Trick) with exact
    exponential decay dynamics and linear Arrhenius thermal-aging holding costs.

    Args:
        params: Dict with:
            - ``prices_eur_per_mwh``: Sequence[float] electricity tariffs (EUR/MWh;
              negative prices supported).
            - ``t_ambient_c``: float or Sequence[float] outdoor ambient (°C).
            - ``dt_hours``: float or Sequence[float] step durations (h, > 0).
            - ``c_thermal_kwh_per_k``: float lumped container thermal mass (kWh/K, > 0).
            - ``ua_amb_kw_per_k``: float ambient thermal conductance (kW/K, >= 0).
            - ``t_init_c``: float initial temperature (°C).
            - ``t_min_c``: float or Sequence[float] lower temperature limit (°C).
            - ``t_max_c``: float or Sequence[float] upper temperature limit (°C).
            - ``q_cool_max_kw``: float or Sequence[float] max cooling power (kW, >= 0).
            - ``q_heat_max_kw``: float or Sequence[float] max heating power (kW, >= 0).
            - ``cop_cool``: float or Sequence[float] cooling COP (> 0).
            - ``cop_heat``: float or Sequence[float] heating COP (> 0).
            - ``q_internal_kw``: optional float or Sequence[float] internal + solar heat (kW).
            - ``arrhenius_holding_cost_eur_per_c``: optional float or Sequence[float]
              linearized thermal aging penalty (EUR/°C per step).
            - ``t_ref_c``: optional float reference temperature for holding cost (°C, default 25.0).
            - ``base_aux_kw``: optional float or Sequence[float] base auxiliary load (kW, >= 0).
            - ``terminal_temperature_mode``: ``"free"``, ``"equal_initial"``, or
              ``"at_most_initial"`` (default ``"free"``).

    Returns:
        Dict with ``t_opt_c``, ``q_cool_kw``, ``q_heat_kw``, ``p_aux_kw``,
        ``aux_energy_kwh``, ``aux_cost_eur``, ``arrhenius_holding_cost_eur``,
        ``total_objective_eur``, ``shadow_prices_eur_per_c``,
        ``max_thermal_balance_error_c``, ``terminal_temperature_c``.
    """
    p = _require_mapping(params, "params")
    prices = _require_series(p["prices_eur_per_mwh"], "prices_eur_per_mwh")
    n_steps = len(prices)

    t_amb = _expand_series(
        p["t_ambient_c"],
        "t_ambient_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    dt_seq = _expand_series(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_value=0.0,
        min_inclusive=False,
    )
    c_th = _require_finite_float(
        p["c_thermal_kwh_per_k"],
        "c_thermal_kwh_per_k",
        min_value=0.0,
        min_inclusive=False,
    )
    ua_amb = _require_finite_float(
        p["ua_amb_kw_per_k"], "ua_amb_kw_per_k", min_value=0.0
    )
    t_init = _require_finite_float(
        p["t_init_c"],
        "t_init_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_min = _expand_series(
        p["t_min_c"],
        "t_min_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_max = _expand_series(
        p["t_max_c"],
        "t_max_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    q_cool_max = _expand_series(
        p["q_cool_max_kw"], "q_cool_max_kw", n_steps, min_value=0.0
    )
    q_heat_max = _expand_series(
        p["q_heat_max_kw"], "q_heat_max_kw", n_steps, min_value=0.0
    )
    cop_cool = _expand_series(
        p["cop_cool"], "cop_cool", n_steps, min_value=0.0, min_inclusive=False
    )
    cop_heat = _expand_series(
        p["cop_heat"], "cop_heat", n_steps, min_value=0.0, min_inclusive=False
    )
    q_int = _expand_series(p.get("q_internal_kw", 0.0), "q_internal_kw", n_steps)
    h_cost = _expand_series(
        p.get("arrhenius_holding_cost_eur_per_c", 0.0),
        "arrhenius_holding_cost_eur_per_c",
        n_steps,
    )
    t_ref = _require_finite_float(
        p.get("t_ref_c", _T_REF_C),
        "t_ref_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    base_aux = _expand_series(
        p.get("base_aux_kw", 0.0), "base_aux_kw", n_steps, min_value=0.0
    )
    term_mode = _normalize_terminal_mode(p.get("terminal_temperature_mode", "free"))

    return _solve_precooling_dp_exact(
        prices_eur_per_mwh=prices,
        t_ambient_c=t_amb,
        dt_hours=dt_seq,
        c_thermal_kwh_per_k=c_th,
        ua_amb_kw_per_k=ua_amb,
        t_init_c=t_init,
        t_min_c=t_min,
        t_max_c=t_max,
        q_cool_max_kw=q_cool_max,
        q_heat_max_kw=q_heat_max,
        cop_cool=cop_cool,
        cop_heat=cop_heat,
        q_internal_kw=q_int,
        arrhenius_holding_cost_eur_per_c=h_cost,
        t_ref_c=t_ref,
        base_aux_kw=base_aux,
        terminal_mode=term_mode,
    )


# ---------------------------------------------------------------------------
# 6. Full Coupled Nonlinear 2-Node Container Simulation & Baseline-Delta KPIs
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ContainerConfig:
    chemistry_name: str
    tms_name: str
    heating_mode: str
    chem: dict[str, float]
    tms: dict[str, float]
    energy_capacity_kwh: float
    nominal_dc_voltage_v: float
    p_charge_max_kw: float
    p_discharge_max_kw: float
    inverter_efficiency: float
    eol_soh_fraction: float
    replacement_cost_eur_per_kwh: float
    eur_per_fade: float
    r_int_ref_ohm: float
    n_series_cells: float
    c_cell: float
    c_cool: float
    ua_cc: float
    ua_amb: float
    base_aux_kw: float
    q_cool_max_kw: float
    q_heat_max_kw: float
    solar_gain_coeff_kw_per_wm2: float | None
    du_dt_cell_override: float | None
    initial_soc: float
    soc_min: float
    soc_max: float
    prior_calendar_fade: float
    t_init_c: float
    t_cool_init_c: float
    t_min_c: list[float]
    t_max_c: list[float]
    baseline_cool_setpoint_c: float
    baseline_heat_setpoint_c: float
    terminal_mode: str
    n_substeps: int
    eig: _TwoNodeEigen


def _parse_container_config(
    p: Mapping[str, Any],
    n_steps: int,
) -> _ContainerConfig:
    chem_name = _normalize_chemistry(p.get("chemistry", "lfp"))
    tms_name = _normalize_tms_architecture(p.get("tms_architecture", "liquid_cooled"))
    heating_mode = _normalize_heating_mode(p.get("heating_mode", "ptc"))
    chem = get_chemistry_preset(chem_name, p.get("chemistry_overrides"))
    tms = get_tms_architecture_preset(tms_name, p.get("tms_overrides"))

    energy_kwh = _require_finite_float(
        p.get("energy_capacity_kwh", _DEFAULT_ENERGY_CAPACITY_KWH),
        "energy_capacity_kwh",
        min_value=0.0,
        min_inclusive=False,
    )
    mwh = energy_kwh / 1000.0
    v_nom = _require_finite_float(
        p.get("nominal_dc_voltage_v", _DEFAULT_NOMINAL_DC_VOLTAGE_V),
        "nominal_dc_voltage_v",
        min_value=0.0,
        min_inclusive=False,
    )
    p_chg_max = _require_finite_float(
        p.get("p_charge_max_kw", energy_kwh * _DEFAULT_MAX_C_RATE_CHARGE),
        "p_charge_max_kw",
        min_value=0.0,
    )
    p_dis_max = _require_finite_float(
        p.get("p_discharge_max_kw", energy_kwh * _DEFAULT_MAX_C_RATE_DISCHARGE),
        "p_discharge_max_kw",
        min_value=0.0,
    )
    inv_eff = _require_finite_float(
        p.get("inverter_efficiency", _DEFAULT_INVERTER_EFFICIENCY),
        "inverter_efficiency",
        min_value=0.0,
        min_inclusive=False,
        max_value=1.0,
    )
    eol_soh = _require_finite_float(
        p.get("eol_soh_fraction", _DEFAULT_EOL_SOH_FRACTION),
        "eol_soh_fraction",
        min_value=0.0,
        min_inclusive=False,
        max_value=1.0,
        max_inclusive=False,
    )
    repl_cost = _require_finite_float(
        p.get("replacement_cost_eur_per_kwh", chem["replacement_cost_eur_per_kwh"]),
        "replacement_cost_eur_per_kwh",
        min_value=0.0,
    )
    eur_per_fade = (energy_kwh * repl_cost) / (1.0 - eol_soh)

    if "r_int_ref_ohm" in p and p["r_int_ref_ohm"] is not None:
        r_ref = _require_finite_float(
            p["r_int_ref_ohm"], "r_int_ref_ohm", min_value=0.0
        )
    else:
        r_ref = _default_r_int_ref_ohm(chem["r_norm_25c"], energy_kwh, v_nom)

    c_cell = _require_finite_float(
        p.get("c_cell_kwh_per_k", chem["c_cell_kwh_per_k_per_mwh"] * mwh),
        "c_cell_kwh_per_k",
        min_value=0.0,
        min_inclusive=False,
    )
    c_cool = _require_finite_float(
        p.get("c_cool_kwh_per_k", tms["c_cool_kwh_per_k_per_mwh"] * mwh),
        "c_cool_kwh_per_k",
        min_value=0.0,
        min_inclusive=False,
    )
    ua_cc = _require_finite_float(
        p.get("ua_cell_cool_kw_per_k", tms["ua_cell_cool_kw_per_k_per_mwh"] * mwh),
        "ua_cell_cool_kw_per_k",
        min_value=0.0,
    )
    ua_amb = _require_finite_float(
        p.get("ua_amb_kw_per_k", tms["ua_amb_kw_per_k_per_mwh"] * mwh),
        "ua_amb_kw_per_k",
        min_value=0.0,
    )
    base_aux = _require_finite_float(
        p.get("base_aux_kw", tms["base_aux_kw_per_mwh"] * mwh),
        "base_aux_kw",
        min_value=0.0,
    )
    q_cool_max = _require_finite_float(
        p.get("q_cool_max_kw", tms["q_cool_max_kw_per_mwh"] * mwh),
        "q_cool_max_kw",
        min_value=0.0,
    )
    q_heat_max = _require_finite_float(
        p.get("q_heat_max_kw", tms["q_heat_max_kw_per_mwh"] * mwh),
        "q_heat_max_kw",
        min_value=0.0,
    )

    sol_coeff: float | None = None
    if (
        "solar_gain_coeff_kw_per_wm2" in p
        and p["solar_gain_coeff_kw_per_wm2"] is not None
    ):
        sol_coeff = _require_finite_float(
            p["solar_gain_coeff_kw_per_wm2"],
            "solar_gain_coeff_kw_per_wm2",
            min_value=0.0,
        )
    du_override: float | None = None
    if (
        "entropic_coeff_v_per_k_cell" in p
        and p["entropic_coeff_v_per_k_cell"] is not None
    ):
        du_override = _require_finite_float(
            p["entropic_coeff_v_per_k_cell"], "entropic_coeff_v_per_k_cell"
        )

    soc_min = _require_finite_float(
        p.get("soc_min", _DEFAULT_SOC_MIN), "soc_min", min_value=0.0, max_value=1.0
    )
    soc_max = _require_finite_float(
        p.get("soc_max", _DEFAULT_SOC_MAX),
        "soc_max",
        min_value=soc_min,
        max_value=1.0,
    )
    init_soc = _require_finite_float(
        p.get("initial_soc", _DEFAULT_INITIAL_SOC),
        "initial_soc",
        min_value=soc_min,
        max_value=soc_max,
    )
    prior_cal = _require_finite_float(
        p.get("prior_calendar_fade", 0.0), "prior_calendar_fade", min_value=0.0
    )
    t_init = _require_finite_float(
        p.get("t_init_c", _DEFAULT_T_INIT_C),
        "t_init_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_cool_init = _require_finite_float(
        p.get("t_cool_init_c", t_init),
        "t_cool_init_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_min_seq = _expand_series(
        p.get("t_min_c", _DEFAULT_T_MIN_C),
        "t_min_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    t_max_seq = _expand_series(
        p.get("t_max_c", _DEFAULT_T_MAX_C),
        "t_max_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    for idx in range(n_steps):
        if t_min_seq[idx] > t_max_seq[idx]:
            raise ValueError(
                f"t_min_c[{idx}] ({t_min_seq[idx]}) must be <= t_max_c[{idx}] ({t_max_seq[idx]})"
            )

    base_cool_sp = _require_finite_float(
        p.get("baseline_cool_setpoint_c", _DEFAULT_BASELINE_COOL_SETPOINT_C),
        "baseline_cool_setpoint_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    base_heat_sp = _require_finite_float(
        p.get("baseline_heat_setpoint_c", _DEFAULT_BASELINE_HEAT_SETPOINT_C),
        "baseline_heat_setpoint_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=base_cool_sp,
    )
    term_mode = _normalize_terminal_mode(
        p.get("terminal_temperature_mode", "at_most_initial")
    )
    n_substeps = _require_positive_int(p.get("n_substeps", 2), "n_substeps")
    eig = _build_two_node_eigen(c_cell, c_cool, ua_cc, ua_amb)

    return _ContainerConfig(
        chemistry_name=chem_name,
        tms_name=tms_name,
        heating_mode=heating_mode,
        chem=chem,
        tms=tms,
        energy_capacity_kwh=energy_kwh,
        nominal_dc_voltage_v=v_nom,
        p_charge_max_kw=p_chg_max,
        p_discharge_max_kw=p_dis_max,
        inverter_efficiency=inv_eff,
        eol_soh_fraction=eol_soh,
        replacement_cost_eur_per_kwh=repl_cost,
        eur_per_fade=eur_per_fade,
        r_int_ref_ohm=r_ref,
        n_series_cells=v_nom / chem["nominal_cell_voltage_v"],
        c_cell=c_cell,
        c_cool=c_cool,
        ua_cc=ua_cc,
        ua_amb=ua_amb,
        base_aux_kw=base_aux,
        q_cool_max_kw=q_cool_max,
        q_heat_max_kw=q_heat_max,
        solar_gain_coeff_kw_per_wm2=sol_coeff,
        du_dt_cell_override=du_override,
        initial_soc=init_soc,
        soc_min=soc_min,
        soc_max=soc_max,
        prior_calendar_fade=prior_cal,
        t_init_c=t_init,
        t_cool_init_c=t_cool_init,
        t_min_c=t_min_seq,
        t_max_c=t_max_seq,
        baseline_cool_setpoint_c=base_cool_sp,
        baseline_heat_setpoint_c=base_heat_sp,
        terminal_mode=term_mode,
        n_substeps=n_substeps,
        eig=eig,
    )


def _realize_bess_step_power(
    *,
    p_req_ac_kw: float,
    t_cell_c: float,
    soc: float,
    dt_hours: float,
    cfg: _ContainerConfig,
    external_soc: bool,
) -> tuple[float, float, float, float, float, float, float, float, bool]:
    """Apply temperature derating + SoC limits to requested AC BESS power.

    Returns:
        (p_chg_ac_kw, p_dis_ac_kw, i_charge_a, soc_next, soc_rate_per_h,
         chg_curtailed_kwh, dis_curtailed_kwh, fec_inc, is_charging)
    """
    chg_fac = _trapezoid_derate(
        t_cell_c,
        cfg.chem["t_chg_cutoff_lo_c"],
        cfg.chem["t_chg_derate_lo_c"],
        cfg.chem["t_chg_derate_hi_c"],
        cfg.chem["t_chg_cutoff_hi_c"],
    )
    dis_fac = _trapezoid_derate(
        t_cell_c,
        cfg.chem["t_dis_cutoff_lo_c"],
        cfg.chem["t_dis_derate_lo_c"],
        cfg.chem["t_dis_derate_hi_c"],
        cfg.chem["t_dis_cutoff_hi_c"],
    )

    p_chg_req = max(0.0, -p_req_ac_kw)
    p_dis_req = max(0.0, p_req_ac_kw)

    p_chg_avail = chg_fac * cfg.p_charge_max_kw
    p_dis_avail = dis_fac * cfg.p_discharge_max_kw

    p_chg_ac = min(p_chg_req, p_chg_avail)
    p_dis_ac = min(p_dis_req, p_dis_avail)

    r_est_dis: float | None = None
    if not external_soc:
        # Enforce SoC box [soc_min, soc_max]
        if p_chg_ac > 0.0:
            max_dc_in_kw = (
                max(0.0, cfg.soc_max - soc) * cfg.energy_capacity_kwh / dt_hours
            )
            p_chg_ac = min(p_chg_ac, max_dc_in_kw / cfg.inverter_efficiency)
        elif p_dis_ac > 0.0:
            max_chem_out_kw = (
                max(0.0, soc - cfg.soc_min) * cfg.energy_capacity_kwh / dt_hours
            )
            r_est_dis, _, _ = _eval_r_int_ohm(
                t_cell_c,
                soc,
                cfg.r_int_ref_ohm,
                cfg.chem["ea_resistance_j_per_mol"],
                cfg.chem["k_soc_lo"],
                cfg.chem["k_soc_hi"],
            )
            k_ohm = (1000.0 * r_est_dis) / (
                cfg.nominal_dc_voltage_v * cfg.nominal_dc_voltage_v
            )
            max_dc_bus = (2.0 * max_chem_out_kw) / (
                1.0 + math.sqrt(1.0 + 4.0 * k_ohm * max_chem_out_kw)
            )
            p_dis_ac = min(p_dis_ac, max_dc_bus * cfg.inverter_efficiency)

    chg_curt_kwh = max(0.0, p_chg_req - p_chg_ac) * dt_hours
    dis_curt_kwh = max(0.0, p_dis_req - p_dis_ac) * dt_hours

    if p_chg_ac > 0.0:
        p_dc_bus = p_chg_ac * cfg.inverter_efficiency
        i_charge_a = (p_dc_bus * 1000.0) / cfg.nominal_dc_voltage_v
        r_est, _, _ = _eval_r_int_ohm(
            t_cell_c,
            soc,
            cfg.r_int_ref_ohm,
            cfg.chem["ea_resistance_j_per_mol"],
            cfg.chem["k_soc_lo"],
            cfg.chem["k_soc_hi"],
        )
        p_ohm_kw = (i_charge_a * i_charge_a * r_est) / 1000.0
        p_chem_kw = max(0.0, p_dc_bus - p_ohm_kw)
        delta_soc = (p_chem_kw * dt_hours) / cfg.energy_capacity_kwh
        soc_next = soc if external_soc else min(cfg.soc_max, soc + delta_soc)
        soc_rate = 0.0 if external_soc else (soc_next - soc) / dt_hours
        fec_inc = (p_dc_bus * dt_hours) / (2.0 * cfg.energy_capacity_kwh)
        return (
            p_chg_ac,
            0.0,
            i_charge_a,
            soc_next,
            soc_rate,
            chg_curt_kwh,
            dis_curt_kwh,
            fec_inc,
            True,
        )

    if p_dis_ac > 0.0:
        p_dc_bus = p_dis_ac / cfg.inverter_efficiency
        i_charge_a = -(p_dc_bus * 1000.0) / cfg.nominal_dc_voltage_v
        if r_est_dis is None:
            r_est_dis, _, _ = _eval_r_int_ohm(
                t_cell_c,
                soc,
                cfg.r_int_ref_ohm,
                cfg.chem["ea_resistance_j_per_mol"],
                cfg.chem["k_soc_lo"],
                cfg.chem["k_soc_hi"],
            )
        p_ohm_kw = (i_charge_a * i_charge_a * r_est_dis) / 1000.0
        p_chem_kw = p_dc_bus + p_ohm_kw
        delta_soc = (p_chem_kw * dt_hours) / cfg.energy_capacity_kwh
        soc_next = soc if external_soc else max(cfg.soc_min, soc - delta_soc)
        soc_rate = 0.0 if external_soc else (soc_next - soc) / dt_hours
        fec_inc = (p_dc_bus * dt_hours) / (2.0 * cfg.energy_capacity_kwh)
        return (
            0.0,
            p_dis_ac,
            i_charge_a,
            soc_next,
            soc_rate,
            chg_curt_kwh,
            dis_curt_kwh,
            fec_inc,
            False,
        )

    return (
        0.0,
        0.0,
        0.0,
        soc,
        0.0,
        chg_curt_kwh,
        dis_curt_kwh,
        0.0,
        False,
    )


def _run_two_node_trajectory(
    *,
    cfg: _ContainerConfig,
    prices_eur_per_mwh: Sequence[float],
    t_ambient_c: Sequence[float],
    bess_power_kw: Sequence[float],
    solar_irradiance_w_m2: Sequence[float],
    dt_hours: Sequence[float],
    soc_external: Sequence[float] | None,
    mode: str,  # "fixed_setpoint" or "scheduled"
    fixed_cool_sp_c: float | None = None,
    fixed_heat_sp_c: float | None = None,
    sched_q_cool_kw: Sequence[float] | None = None,
    sched_q_heat_kw: Sequence[float] | None = None,
    include_timeseries: bool = True,
) -> dict[str, Any]:
    """Simulate full 2-node nonlinear electro-thermal + Arrhenius trajectory."""
    n_steps = len(prices_eur_per_mwh)
    z = cfg.chem["z_cal"]
    inv_z = 1.0 / z
    s_cal = cfg.prior_calendar_fade**inv_z if cfg.prior_calendar_fade > 0.0 else 0.0
    prev_cal_fade = cfg.prior_calendar_fade

    # Cache ETD4RK coefficients for uniform dt_hours (major speedup for 35,040 steps)
    etd_cache: dict[float, _ETD4RKStepCoeffs] = {}
    # Linear sensitivity dT_cell_end / dQ_net for exact 1-step deadband control
    q_gain_cache: dict[float, float] = {}

    def _get_etd_and_gain(dt_t: float) -> tuple[_ETD4RKStepCoeffs, float]:
        cf = etd_cache.get(dt_t)
        if cf is None:
            cf = _build_etd4rk_coeffs(cfg.eig, dt_t / cfg.n_substeps)
            etd_cache[dt_t] = cf
            # Exact linear step response of T_cell_end to +1 kW into coolant node:
            # b_cool = 1 / C_cool -> y_end = dt * phi1(dt*lam) * vi_2 * (1 / C_cool)
            _, p1_1, _, _ = _phi_functions(dt_t * cfg.eig.lam1)
            _, p1_2, _, _ = _phi_functions(dt_t * cfg.eig.lam2)
            dy1 = dt_t * p1_1 * (cfg.eig.vi12 / cfg.c_cool)
            dy2 = dt_t * p1_2 * (cfg.eig.vi22 / cfg.c_cool)
            gain = cfg.eig.v11 * dy1 + cfg.eig.v12 * dy2
            q_gain_cache[dt_t] = max(1e-9, gain)
        return (cf, q_gain_cache[dt_t])

    t_cell = cfg.t_init_c
    t_cool = cfg.t_cool_init_c
    soc = soc_external[0] if soc_external is not None else cfg.initial_soc
    soc_start = soc

    # Output series
    t_cell_series: list[float] = [0.0] * n_steps
    t_cool_series: list[float] = [0.0] * n_steps
    q_cool_series: list[float] = [0.0] * n_steps
    q_heat_series: list[float] = [0.0] * n_steps
    p_aux_series: list[float] = [0.0] * n_steps
    cop_cool_series: list[float] = [0.0] * n_steps
    cop_heat_series: list[float] = [0.0] * n_steps
    chg_derate_series: list[float] = [0.0] * n_steps
    dis_derate_series: list[float] = [0.0] * n_steps
    runaway_margin_series: list[float] = [0.0] * n_steps
    soc_series: list[float] = [0.0] * n_steps
    cum_fade_pct_series: list[float] = [0.0] * n_steps

    # Internal terms for DP linearization & exact math.fsum KPI accumulation
    t_cell_avg_series: list[float] = [0.0] * n_steps
    q_cell_heat_series: list[float] = [0.0] * n_steps
    q_solar_series: list[float] = [0.0] * n_steps
    k_cal_pow_dt_series: list[float] = [0.0] * n_steps
    d_cyc_dt_series: list[float] = [0.0] * n_steps

    aux_kwh_terms: list[float] = [0.0] * n_steps
    aux_cost_terms: list[float] = [0.0] * n_steps
    chg_ac_kwh_terms: list[float] = [0.0] * n_steps
    dis_ac_kwh_terms: list[float] = [0.0] * n_steps
    chg_curt_terms: list[float] = [0.0] * n_steps
    dis_curt_terms: list[float] = [0.0] * n_steps
    cyc_fade_terms: list[float] = [0.0] * n_steps
    warn_hours_terms: list[float] = [0.0] * n_steps
    plating_hours_terms: list[float] = [0.0] * n_steps
    dt_terms: list[float] = [0.0] * n_steps

    max_residual_kwh = 0.0
    max_cell_temp = -math.inf
    min_cell_temp = math.inf
    min_runaway_margin = math.inf
    cum_cyc_fade = 0.0

    cool_sp = (
        fixed_cool_sp_c if fixed_cool_sp_c is not None else cfg.baseline_cool_setpoint_c
    )
    heat_sp = (
        fixed_heat_sp_c if fixed_heat_sp_c is not None else cfg.baseline_heat_setpoint_c
    )

    for t in range(n_steps):
        dt_t = dt_hours[t]
        dt_terms[t] = dt_t
        t_amb_t = t_ambient_c[t]
        q_sol_t = _solar_gain_kw_from_irradiance(
            solar_irradiance_w_m2[t], cfg.ua_amb, cfg.solar_gain_coeff_kw_per_wm2
        )
        q_solar_series[t] = q_sol_t

        if soc_external is not None:
            soc = soc_external[t]

        chg_fac = _trapezoid_derate(
            t_cell,
            cfg.chem["t_chg_cutoff_lo_c"],
            cfg.chem["t_chg_derate_lo_c"],
            cfg.chem["t_chg_derate_hi_c"],
            cfg.chem["t_chg_cutoff_hi_c"],
        )
        dis_fac = _trapezoid_derate(
            t_cell,
            cfg.chem["t_dis_cutoff_lo_c"],
            cfg.chem["t_dis_derate_lo_c"],
            cfg.chem["t_dis_derate_hi_c"],
            cfg.chem["t_dis_cutoff_hi_c"],
        )
        chg_derate_series[t] = chg_fac
        dis_derate_series[t] = dis_fac

        (
            p_chg_ac,
            p_dis_ac,
            i_charge_a,
            soc_next,
            soc_rate,
            chg_curt_kwh,
            dis_curt_kwh,
            fec_inc,
            is_charging,
        ) = _realize_bess_step_power(
            p_req_ac_kw=bess_power_kw[t],
            t_cell_c=t_cell,
            soc=soc,
            dt_hours=dt_t,
            cfg=cfg,
            external_soc=soc_external is not None,
        )

        cf, cell_q_gain = _get_etd_and_gain(dt_t)

        if mode == "fixed_setpoint":
            # Predict uncontrolled cell temperature
            tc_free, _, _, _, _, _, _, _ = _integrate_two_node_etd4rk(
                t_cell_0=t_cell,
                t_cool_0=t_cool,
                t_ambient_c=t_amb_t,
                dt_hours=dt_t,
                i_charge_a=i_charge_a,
                soc_0=soc,
                soc_rate_per_h=soc_rate,
                q_solar_kw=q_sol_t,
                q_cool_kw=0.0,
                q_heat_kw=0.0,
                c_cell=cfg.c_cell,
                c_cool=cfg.c_cool,
                ua_amb=cfg.ua_amb,
                eig=cfg.eig,
                r_int_ref_ohm=cfg.r_int_ref_ohm,
                ea_resistance_j_per_mol=cfg.chem["ea_resistance_j_per_mol"],
                k_soc_lo=cfg.chem["k_soc_lo"],
                k_soc_hi=cfg.chem["k_soc_hi"],
                n_series_cells=cfg.n_series_cells,
                du_dt_base=cfg.chem["entropic_du_dt_base_v_per_k"],
                du_dt_slope=cfg.chem["entropic_du_dt_slope_v_per_k"],
                du_dt_cell_override=cfg.du_dt_cell_override,
                n_substeps=cfg.n_substeps,
                coeffs_override=cf,
            )
            if tc_free > cool_sp:
                q_cool_t = min(
                    cfg.q_cool_max_kw, max(0.0, (tc_free - cool_sp) / cell_q_gain)
                )
                q_heat_t = 0.0
            elif tc_free < heat_sp:
                q_cool_t = 0.0
                q_heat_t = min(
                    cfg.q_heat_max_kw, max(0.0, (heat_sp - tc_free) / cell_q_gain)
                )
            else:
                q_cool_t = 0.0
                q_heat_t = 0.0
        else:
            q_cool_t = sched_q_cool_kw[t] if sched_q_cool_kw is not None else 0.0
            q_heat_t = sched_q_heat_kw[t] if sched_q_heat_kw is not None else 0.0

        tc_end, tk_end, tc_avg, tk_avg, qj_avg, qe_avg, _, res_kwh = (
            _integrate_two_node_etd4rk(
                t_cell_0=t_cell,
                t_cool_0=t_cool,
                t_ambient_c=t_amb_t,
                dt_hours=dt_t,
                i_charge_a=i_charge_a,
                soc_0=soc,
                soc_rate_per_h=soc_rate,
                q_solar_kw=q_sol_t,
                q_cool_kw=q_cool_t,
                q_heat_kw=q_heat_t,
                c_cell=cfg.c_cell,
                c_cool=cfg.c_cool,
                ua_amb=cfg.ua_amb,
                eig=cfg.eig,
                r_int_ref_ohm=cfg.r_int_ref_ohm,
                ea_resistance_j_per_mol=cfg.chem["ea_resistance_j_per_mol"],
                k_soc_lo=cfg.chem["k_soc_lo"],
                k_soc_hi=cfg.chem["k_soc_hi"],
                n_series_cells=cfg.n_series_cells,
                du_dt_base=cfg.chem["entropic_du_dt_base_v_per_k"],
                du_dt_slope=cfg.chem["entropic_du_dt_slope_v_per_k"],
                du_dt_cell_override=cfg.du_dt_cell_override,
                n_substeps=cfg.n_substeps,
                coeffs_override=cf,
            )
        )

        # In scheduled mode, enforce hard cell-temperature & terminal envelope against 2-node lag
        if mode == "scheduled":
            step_lo = cfg.t_min_c[t]
            step_hi = cfg.t_max_c[t]
            if t == n_steps - 1:
                if cfg.terminal_mode == "at_most_initial":
                    if cfg.t_init_c >= step_lo:
                        step_hi = min(step_hi, cfg.t_init_c)
                elif cfg.terminal_mode == "equal_initial":
                    if step_lo <= cfg.t_init_c <= step_hi:
                        step_lo = cfg.t_init_c
                        step_hi = cfg.t_init_c
            for _ in range(4):
                if tc_end > step_hi + 1e-9 and (
                    q_heat_t > 0.0 or q_cool_t < cfg.q_cool_max_kw
                ):
                    need_cool = (tc_end - step_hi) / cell_q_gain
                    reduce_heat = min(q_heat_t, need_cool)
                    q_heat_t -= reduce_heat
                    rem_cool = need_cool - reduce_heat
                    if rem_cool > 0.0:
                        q_cool_t = min(cfg.q_cool_max_kw, q_cool_t + rem_cool)
                elif tc_end < step_lo - 1e-9 and (
                    q_cool_t > 0.0 or q_heat_t < cfg.q_heat_max_kw
                ):
                    need_heat = (step_lo - tc_end) / cell_q_gain
                    reduce_cool = min(q_cool_t, need_heat)
                    q_cool_t -= reduce_cool
                    rem_heat = need_heat - reduce_cool
                    if rem_heat > 0.0:
                        q_heat_t = min(cfg.q_heat_max_kw, q_heat_t + rem_heat)
                else:
                    break
                tc_end, tk_end, tc_avg, tk_avg, qj_avg, qe_avg, _, res_kwh = (
                    _integrate_two_node_etd4rk(
                        t_cell_0=t_cell,
                        t_cool_0=t_cool,
                        t_ambient_c=t_amb_t,
                        dt_hours=dt_t,
                        i_charge_a=i_charge_a,
                        soc_0=soc,
                        soc_rate_per_h=soc_rate,
                        q_solar_kw=q_sol_t,
                        q_cool_kw=q_cool_t,
                        q_heat_kw=q_heat_t,
                        c_cell=cfg.c_cell,
                        c_cool=cfg.c_cool,
                        ua_amb=cfg.ua_amb,
                        eig=cfg.eig,
                        r_int_ref_ohm=cfg.r_int_ref_ohm,
                        ea_resistance_j_per_mol=cfg.chem["ea_resistance_j_per_mol"],
                        k_soc_lo=cfg.chem["k_soc_lo"],
                        k_soc_hi=cfg.chem["k_soc_hi"],
                        n_series_cells=cfg.n_series_cells,
                        du_dt_base=cfg.chem["entropic_du_dt_base_v_per_k"],
                        du_dt_slope=cfg.chem["entropic_du_dt_slope_v_per_k"],
                        du_dt_cell_override=cfg.du_dt_cell_override,
                        n_substeps=cfg.n_substeps,
                        coeffs_override=cf,
                    )
                )

        # Evaluate COP at realized coolant temperature
        cop_c_t, cop_h_t, _, _ = _eval_tms_cop(
            t_amb_t, tk_avg, cfg.tms, cfg.heating_mode
        )
        p_aux_t = cfg.base_aux_kw + q_cool_t / cop_c_t + q_heat_t / cop_h_t
        e_aux_t = p_aux_t * dt_t

        # Exact Arrhenius calendar + cycle degradation at step-average cell temp
        soc_mid = 0.5 * (soc + soc_next)
        k_cal = _eval_calendar_rate(tc_avg, soc_mid, cfg.chem)
        k_pow_dt = (k_cal**inv_z) * dt_t if k_cal > 0.0 else 0.0
        k_cal_pow_dt_series[t] = k_pow_dt
        s_cal += k_pow_dt
        new_cal_fade = s_cal**z if s_cal > 0.0 else 0.0
        prev_cal_fade = new_cal_fade

        c_rate = (abs(i_charge_a) * cfg.nominal_dc_voltage_v) / (
            cfg.energy_capacity_kwh * 1000.0
        )
        cyc_inc, d_cyc_dt, _ = _eval_cycle_fade_and_deriv(
            tc_avg, fec_inc, c_rate, is_charging, cfg.chem
        )
        d_cyc_dt_series[t] = d_cyc_dt
        cyc_fade_terms[t] = cyc_inc
        cum_cyc_fade += cyc_inc

        # Record state & KPI terms
        t_cell = tc_end
        t_cool = tk_end
        soc = soc_next

        t_cell_series[t] = t_cell
        t_cool_series[t] = t_cool
        t_cell_avg_series[t] = tc_avg
        q_cell_heat_series[t] = qj_avg + qe_avg
        q_cool_series[t] = q_cool_t
        q_heat_series[t] = q_heat_t
        p_aux_series[t] = p_aux_t
        cop_cool_series[t] = cop_c_t
        cop_heat_series[t] = cop_h_t
        soc_series[t] = soc
        cum_fade_pct_series[t] = (
            (new_cal_fade - cfg.prior_calendar_fade) + cum_cyc_fade
        ) * 100.0

        margin_t = cfg.chem["t_runaway_onset_c"] - t_cell
        runaway_margin_series[t] = margin_t
        max_residual_kwh = max(max_residual_kwh, abs(res_kwh))
        if t_cell > max_cell_temp:
            max_cell_temp = t_cell
        if t_cell < min_cell_temp:
            min_cell_temp = t_cell
        if margin_t < min_runaway_margin:
            min_runaway_margin = margin_t
        if t_cell >= cfg.chem["t_warning_c"]:
            warn_hours_terms[t] = dt_t
        if is_charging and tc_avg < cfg.chem["t_chg_derate_lo_c"]:
            plating_hours_terms[t] = dt_t

        aux_kwh_terms[t] = e_aux_t
        aux_cost_terms[t] = e_aux_t * (prices_eur_per_mwh[t] / 1000.0)
        chg_ac_kwh_terms[t] = p_chg_ac * dt_t
        dis_ac_kwh_terms[t] = p_dis_ac * dt_t
        chg_curt_terms[t] = chg_curt_kwh
        dis_curt_terms[t] = dis_curt_kwh

    total_cal_fade = max(0.0, prev_cal_fade - cfg.prior_calendar_fade)
    total_cyc_fade = math.fsum(cyc_fade_terms)
    total_fade = total_cal_fade + total_cyc_fade

    tms_aux_kwh = math.fsum(aux_kwh_terms)
    tms_aux_cost_eur = math.fsum(aux_cost_terms)
    deg_cost_eur = total_fade * cfg.eur_per_fade
    total_cost_eur = math.fsum((tms_aux_cost_eur, deg_cost_eur))

    e_chg_ac = math.fsum(chg_ac_kwh_terms)
    e_dis_ac = math.fsum(dis_ac_kwh_terms)
    delta_e_soc = (soc - soc_start) * cfg.energy_capacity_kwh
    num_energy = e_dis_ac + max(0.0, delta_e_soc) * cfg.inverter_efficiency
    den_gross = e_chg_ac + max(0.0, -delta_e_soc) / cfg.inverter_efficiency
    gross_rte = min(1.0, num_energy / den_gross) if den_gross > 1e-12 else 0.0
    den_net = den_gross + tms_aux_kwh
    net_rte = (
        min(1.0, num_energy / den_net) if den_gross > 1e-12 and den_net > 0.0 else 0.0
    )

    # Exact total-horizon Arrhenius temperature sensitivity dCost_deg / dT_t (EUR/C)
    s_final_pow = (s_cal ** (z - 1.0)) if s_cal > 0.0 else 0.0
    ea_cal_over_r = cfg.chem["ea_cal_j_per_mol"] / _GAS_CONSTANT_J_PER_MOL_K
    arrh_sens_eur_per_c: list[float] = [0.0] * n_steps
    for t in range(n_steps):
        t_k = max(1.0, t_cell_avg_series[t] + _KELVIN_OFFSET)
        d_cal_t = s_final_pow * k_cal_pow_dt_series[t] * (ea_cal_over_r / (t_k * t_k))
        arrh_sens_eur_per_c[t] = (d_cal_t + d_cyc_dt_series[t]) * cfg.eur_per_fade

    result: dict[str, Any] = {
        "tms_aux_kwh": tms_aux_kwh,
        "tms_aux_cost_eur": tms_aux_cost_eur,
        "calendar_fade_pct": total_cal_fade * 100.0,
        "cycle_fade_pct": total_cyc_fade * 100.0,
        "capacity_fade_pct": total_fade * 100.0,
        "degradation_cost_eur": deg_cost_eur,
        "total_tms_and_deg_cost_eur": total_cost_eur,
        "charge_ac_kwh": e_chg_ac,
        "discharge_ac_kwh": e_dis_ac,
        "gross_rte": gross_rte,
        "net_rte": net_rte,
        "rte_tms_penalty_pct": max(0.0, (gross_rte - net_rte) * 100.0),
        "charge_curtailed_kwh": math.fsum(chg_curt_terms),
        "discharge_curtailed_kwh": math.fsum(dis_curt_terms),
        "max_cell_temp_c": max_cell_temp,
        "min_cell_temp_c": min_cell_temp,
        "min_runaway_margin_c": min_runaway_margin,
        "thermal_warning_hours": math.fsum(warn_hours_terms),
        "plating_risk_hours": math.fsum(plating_hours_terms),
        "energy_balance_max_residual_kwh": max_residual_kwh,
        "final_cell_temp_c": t_cell,
        "final_cool_temp_c": t_cool,
        "final_soc": soc,
        # Internal helper arrays (stripped before returning public dict)
        "_t_cell_series": t_cell_series,
        "_t_cool_series": t_cool_series,
        "_arrh_sens_eur_per_c": arrh_sens_eur_per_c,
        "_q_cell_heat_series": q_cell_heat_series,
        "_q_solar_series": q_solar_series,
        "_cop_cool_series": cop_cool_series,
        "_cop_heat_series": cop_heat_series,
    }
    if include_timeseries:
        result["t_cell_c"] = t_cell_series
        result["t_cool_c"] = t_cool_series
        result["q_cool_kw"] = q_cool_series
        result["q_heat_kw"] = q_heat_series
        result["p_aux_kw"] = p_aux_series
        result["cop_cool"] = cop_cool_series
        result["cop_heat"] = cop_heat_series
        result["charge_derating_factor"] = chg_derate_series
        result["discharge_derating_factor"] = dis_derate_series
        result["runaway_margin_c"] = runaway_margin_series
        result["soc"] = soc_series
        result["cumulative_fade_pct"] = cum_fade_pct_series
    return result


def _strip_internal_keys(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def _build_negative_price_mode_caps(
    *,
    prices_eur_per_mwh: Sequence[float],
    t_ambient_c: Sequence[float],
    t_init_c: float,
    t_min_c: Sequence[float],
    t_max_c: Sequence[float],
    q_internal_kw: Sequence[float],
    ua_amb_kw_per_k: float,
    q_cool_max_kw: float,
    q_heat_max_kw: float,
) -> tuple[list[float], list[float]]:
    """Prevent non-physical simultaneous heating + cooling dumping at negative prices.

    Preserves heating capability when starting below ``t_min_c`` or ramping ``t_min_c``
    upward, and preserves cooling capability when starting above ``t_max_c`` or ramping
    ``t_max_c`` downward.
    """
    n = len(prices_eur_per_mwh)
    qc_caps = [q_cool_max_kw] * n
    qh_caps = [q_heat_max_kw] * n
    for t in range(n):
        if prices_eur_per_mwh[t] < 0.0:
            prev_lo = t_init_c if t == 0 else t_min_c[t - 1]
            prev_hi = t_init_c if t == 0 else t_max_c[t - 1]
            needs_heat = prev_lo < t_min_c[t]
            needs_cool = prev_hi > t_max_c[t]
            if needs_heat and not needs_cool:
                qc_caps[t] = 0.0
                continue
            if needs_cool and not needs_heat:
                qh_caps[t] = 0.0
                continue
            if needs_heat and needs_cool:
                continue
            t_mid = 0.5 * (t_min_c[t] + t_max_c[t])
            net_gain = q_internal_kw[t] + ua_amb_kw_per_k * (t_ambient_c[t] - t_mid)
            if net_gain >= 0.0 or t_ambient_c[t] >= t_min_c[t]:
                qh_caps[t] = 0.0
            else:
                qc_caps[t] = 0.0
    return (qc_caps, qh_caps)


def _is_trajectory_feasible(
    *,
    run: Mapping[str, Any],
    cfg: _ContainerConfig,
) -> bool:
    """Return True if a realized 2-node trajectory satisfies all thermal & terminal bounds."""
    t_cell_seq: Sequence[float] = run["_t_cell_series"]
    n_steps = len(t_cell_seq)
    for t in range(n_steps):
        if (
            t_cell_seq[t] < cfg.t_min_c[t] - _BASE_FEAS_TOL
            or t_cell_seq[t] > cfg.t_max_c[t] + _BASE_FEAS_TOL
        ):
            return False
    t_end = t_cell_seq[n_steps - 1]
    if cfg.terminal_mode == "at_most_initial":
        return t_end <= cfg.t_init_c + _BASE_FEAS_TOL
    if cfg.terminal_mode == "equal_initial":
        return abs(t_end - cfg.t_init_c) <= _BASE_FEAS_TOL
    return True


def evaluate_setpoint_tradeoff(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate static cooling-setpoint Pareto tradeoff (TMS aux vs Arrhenius fade).

    Args:
        params: Same simulation inputs as ``simulate_bess_thermal_management``,
            plus ``candidate_cool_setpoints_c`` (Sequence[float], default
            ``(15.0, 20.0, 25.0, 30.0, 35.0)``).

    Returns:
        Dict with ``setpoints`` (list of per-setpoint KPI dicts),
        ``best_static_setpoint_c``, and ``best_total_cost_eur``.
    """
    p = _require_mapping(params, "params")
    prices = _require_series(p["prices_eur_per_mwh"], "prices_eur_per_mwh")
    n_steps = len(prices)
    t_amb = _expand_series(
        p["t_ambient_c"],
        "t_ambient_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    bess_power = _expand_series(p.get("bess_power_kw", 0.0), "bess_power_kw", n_steps)
    solar_irr = _expand_series(
        p.get("solar_irradiance_w_m2", 0.0),
        "solar_irradiance_w_m2",
        n_steps,
        min_value=0.0,
    )
    dt_seq = _expand_series(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_value=0.0,
        min_inclusive=False,
    )
    soc_ext: list[float] | None = None
    if "soc_series" in p and p["soc_series"] is not None:
        soc_ext = _expand_series(
            p["soc_series"], "soc_series", n_steps, min_value=0.0, max_value=1.0
        )

    candidates = _require_series(
        p.get("candidate_cool_setpoints_c", (15.0, 20.0, 25.0, 30.0, 35.0)),
        "candidate_cool_setpoints_c",
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    cfg = _parse_container_config(p, n_steps)
    total_hours = math.fsum(dt_seq)
    ann_scale = _HOURS_PER_YEAR / total_hours if total_hours > 0.0 else 1.0

    rows: list[dict[str, float]] = []
    best_sp = candidates[0]
    best_cost = math.inf

    for sp_c in candidates:
        heat_sp = min(cfg.baseline_heat_setpoint_c, sp_c)
        run = _run_two_node_trajectory(
            cfg=cfg,
            prices_eur_per_mwh=prices,
            t_ambient_c=t_amb,
            bess_power_kw=bess_power,
            solar_irradiance_w_m2=solar_irr,
            dt_hours=dt_seq,
            soc_external=soc_ext,
            mode="fixed_setpoint",
            fixed_cool_sp_c=sp_c,
            fixed_heat_sp_c=heat_sp,
            include_timeseries=False,
        )
        tot_cost = float(run["total_tms_and_deg_cost_eur"])
        rows.append(
            {
                "cool_setpoint_c": sp_c,
                "tms_aux_kwh": float(run["tms_aux_kwh"]),
                "tms_aux_cost_eur": float(run["tms_aux_cost_eur"]),
                "capacity_fade_pct": float(run["capacity_fade_pct"]),
                "annualized_fade_pct": float(run["capacity_fade_pct"]) * ann_scale,
                "degradation_cost_eur": float(run["degradation_cost_eur"]),
                "total_tms_and_deg_cost_eur": tot_cost,
                "net_rte": float(run["net_rte"]),
                "max_cell_temp_c": float(run["max_cell_temp_c"]),
            }
        )
        if tot_cost < best_cost:
            best_cost = tot_cost
            best_sp = sp_c

    return {
        "setpoints": rows,
        "best_static_setpoint_c": best_sp,
        "best_total_cost_eur": best_cost,
    }


def simulate_bess_thermal_management(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run coupled electro-thermal BESS TMS baseline vs optimal pre-cooling study.

    Compares:
    - ``baseline``: Fixed-setpoint deadband TMS evaluated on the coupled 2-node
      ETD4RK electro-thermal ODE + nonlinear Arrhenius degradation + derating.
    - ``optimized``: Tariff-and-Arrhenius-aware pre-cooling TMS solved via the
      exact O(T log T) Slope Trick DP (with 1 SLP linearization refinement pass)
      and replayed on the identical 2-node ETD4RK + Arrhenius + derating physics.

    Args:
        params: Dict with:
            - ``prices_eur_per_mwh``: Sequence[float] electricity tariffs (EUR/MWh).
            - ``t_ambient_c``: float or Sequence[float] outdoor ambient (°C).
            - ``bess_power_kw``: optional float or Sequence[float] AC BESS dispatch
              (kW; positive=discharge, negative=charge; default 0.0).
            - ``solar_irradiance_w_m2``: optional float or Sequence[float] (>= 0).
            - ``dt_hours``: optional float or Sequence[float] step duration (h, default 1.0).
            - ``soc_series``: optional Sequence[float] external SoC profile in [0, 1].
            - ``chemistry``: ``"lfp"``, ``"nmc_622"``, ``"nmc_811"``, ``"lto"``, or ``"custom"``.
            - ``tms_architecture``: ``"liquid_cooled"`` or ``"air_cooled"``.
            - ``heating_mode``: ``"ptc"`` or ``"heat_pump"``.
            - Optional overrides & sizing: ``energy_capacity_kwh``, ``nominal_dc_voltage_v``,
              ``p_charge_max_kw``, ``p_discharge_max_kw``, ``inverter_efficiency``,
              ``replacement_cost_eur_per_kwh``, ``eol_soh_fraction``, ``r_int_ref_ohm``,
              ``c_cell_kwh_per_k``, ``c_cool_kwh_per_k``, ``ua_cell_cool_kw_per_k``,
              ``ua_amb_kw_per_k``, ``base_aux_kw``, ``q_cool_max_kw``, ``q_heat_max_kw``,
              ``t_init_c``, ``t_cool_init_c``, ``t_min_c``, ``t_max_c``,
              ``baseline_cool_setpoint_c``, ``baseline_heat_setpoint_c``,
              ``terminal_temperature_mode``, ``include_timeseries`` (bool, default True),
              ``chemistry_overrides``, ``tms_overrides``.

    Returns:
        Dict with ``inputs_summary``, ``baseline``, ``optimized``, and ``comparison``.
    """
    p = _require_mapping(params, "params")
    prices = _require_series(p["prices_eur_per_mwh"], "prices_eur_per_mwh")
    n_steps = len(prices)

    t_amb = _expand_series(
        p["t_ambient_c"],
        "t_ambient_c",
        n_steps,
        min_value=_MIN_ABSOLUTE_TEMP_C,
        max_value=_MAX_ABSOLUTE_TEMP_C,
    )
    bess_power = _expand_series(p.get("bess_power_kw", 0.0), "bess_power_kw", n_steps)
    solar_irr = _expand_series(
        p.get("solar_irradiance_w_m2", 0.0),
        "solar_irradiance_w_m2",
        n_steps,
        min_value=0.0,
    )
    dt_seq = _expand_series(
        p.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        n_steps,
        min_value=0.0,
        min_inclusive=False,
    )
    soc_ext: list[float] | None = None
    if "soc_series" in p and p["soc_series"] is not None:
        soc_ext = _expand_series(
            p["soc_series"], "soc_series", n_steps, min_value=0.0, max_value=1.0
        )
    include_ts = _require_bool(p.get("include_timeseries", True), "include_timeseries")

    cfg = _parse_container_config(p, n_steps)
    total_hours = math.fsum(dt_seq)

    # 1. Baseline fixed-setpoint trajectory on full 2-node nonlinear physics
    baseline_raw = _run_two_node_trajectory(
        cfg=cfg,
        prices_eur_per_mwh=prices,
        t_ambient_c=t_amb,
        bess_power_kw=bess_power,
        solar_irradiance_w_m2=solar_irr,
        dt_hours=dt_seq,
        soc_external=soc_ext,
        mode="fixed_setpoint",
        fixed_cool_sp_c=cfg.baseline_cool_setpoint_c,
        fixed_heat_sp_c=cfg.baseline_heat_setpoint_c,
        include_timeseries=include_ts,
    )

    # 2. Exact O(T log T) Slope Trick pre-cooling DP + 1 SLP refinement iteration
    c_th_total = cfg.c_cell + cfg.c_cool
    t_lumped_init = (
        cfg.c_cell * cfg.t_init_c + cfg.c_cool * cfg.t_cool_init_c
    ) / c_th_total
    full_qc_caps = [cfg.q_cool_max_kw] * n_steps
    full_qh_caps = [cfg.q_heat_max_kw] * n_steps
    base_aux_seq = [cfg.base_aux_kw] * n_steps

    ref_run = baseline_raw
    opt_raw: dict[str, Any] | None = None
    opt_key: tuple[bool, float] = (True, math.inf)
    best_dp_sol: dict[str, Any] | None = None

    for slp_iter in range(2):
        if slp_iter == 0:
            q_int_seq = [
                ref_run["_q_cell_heat_series"][t] + ref_run["_q_solar_series"][t]
                for t in range(n_steps)
            ]
            cop_c_seq = ref_run["_cop_cool_series"]
            cop_h_seq = ref_run["_cop_heat_series"]
            h_cost_seq = ref_run["_arrh_sens_eur_per_c"]
        else:
            # Damped midpoint linearization between baseline and iter-0 candidate
            # avoids overshoot oscillations on steep nonlinear Arrhenius curves
            q_int_seq = [
                0.5
                * (
                    baseline_raw["_q_cell_heat_series"][t]
                    + ref_run["_q_cell_heat_series"][t]
                )
                + ref_run["_q_solar_series"][t]
                for t in range(n_steps)
            ]
            cop_c_seq = [
                0.5
                * (baseline_raw["_cop_cool_series"][t] + ref_run["_cop_cool_series"][t])
                for t in range(n_steps)
            ]
            cop_h_seq = [
                0.5
                * (baseline_raw["_cop_heat_series"][t] + ref_run["_cop_heat_series"][t])
                for t in range(n_steps)
            ]
            h_cost_seq = [
                0.5
                * (
                    baseline_raw["_arrh_sens_eur_per_c"][t]
                    + ref_run["_arrh_sens_eur_per_c"][t]
                )
                for t in range(n_steps)
            ]

        # Tighten DP upper bound slightly for steady-state cell-to-coolant delta-T
        margin_adj_seq: list[float] = []
        t_max_dp: list[float] = []
        for t in range(n_steps):
            if cfg.ua_cc > 0.0:
                dt_cell_cool = max(0.0, ref_run["_q_cell_heat_series"][t] / cfg.ua_cc)
                margin_adj = (cfg.c_cool / c_th_total) * dt_cell_cool
            else:
                margin_adj = 0.0
            margin_adj_seq.append(margin_adj)
            t_max_dp.append(max(cfg.t_min_c[t], cfg.t_max_c[t] - margin_adj))

        # Encode terminal target cfg.t_init_c via final-step DP bounds rather than
        # conflating it with t_lumped_init (which differs when t_cool_init_c != t_init_c)
        t_min_term = list(cfg.t_min_c)
        t_max_term_raw = list(cfg.t_max_c)
        t_min_term_tight = list(cfg.t_min_c)
        t_max_term_tight = list(t_max_dp)
        last = n_steps - 1
        if slp_iter == 0:
            term_lag_offset = -margin_adj_seq[last]
        else:
            term_lag_offset = (cfg.c_cool / c_th_total) * (
                ref_run["_t_cool_series"][last] - ref_run["_t_cell_series"][last]
            )
        if cfg.terminal_mode == "at_most_initial":
            t_max_term_raw[last] = min(cfg.t_max_c[last], cfg.t_init_c)
            if cfg.t_init_c >= cfg.t_min_c[last]:
                # Only tighten downward (never relax above cfg.t_init_c)
                hi_adj = min(cfg.t_init_c, cfg.t_init_c + term_lag_offset)
                t_max_term_tight[last] = min(
                    t_max_dp[last],
                    max(cfg.t_min_c[last], hi_adj),
                )
            else:
                t_max_term_tight[last] = min(t_max_dp[last], cfg.t_init_c)
        elif cfg.terminal_mode == "equal_initial":
            t_min_term[last] = max(cfg.t_min_c[last], cfg.t_init_c)
            t_max_term_raw[last] = min(cfg.t_max_c[last], cfg.t_init_c)
            if cfg.t_min_c[last] <= cfg.t_init_c <= cfg.t_max_c[last]:
                target_tight = max(
                    cfg.t_min_c[last],
                    min(cfg.t_max_c[last], cfg.t_init_c + term_lag_offset),
                )
                t_min_term_tight[last] = target_tight
                t_max_term_tight[last] = target_tight
            else:
                t_min_term_tight[last] = t_min_term[last]
                t_max_term_tight[last] = t_max_term_raw[last]

        term_bounds_valid = t_min_term[last] <= t_max_term_raw[last]
        qc_caps, qh_caps = _build_negative_price_mode_caps(
            prices_eur_per_mwh=prices,
            t_ambient_c=t_amb,
            t_init_c=t_lumped_init,
            t_min_c=t_min_term if term_bounds_valid else cfg.t_min_c,
            t_max_c=t_max_term_raw if term_bounds_valid else cfg.t_max_c,
            q_internal_kw=q_int_seq,
            ua_amb_kw_per_k=cfg.ua_amb,
            q_cool_max_kw=cfg.q_cool_max_kw,
            q_heat_max_kw=cfg.q_heat_max_kw,
        )

        # Monotone feasibility fallback cascade:
        # 1) tightened bounds + negative-price mode interlock + requested terminal bounds
        # 2) untightened caller bounds + mode interlock + requested terminal bounds
        # 3) untightened caller bounds + unmasked full caps + requested terminal bounds
        # 4) untightened caller bounds + unmasked full caps + free terminal bounds
        dp_tiers: list[
            tuple[Sequence[float], Sequence[float], Sequence[float], Sequence[float]]
        ] = [
            (t_min_term_tight, t_max_term_tight, qc_caps, qh_caps),
            (t_min_term, t_max_term_raw, qc_caps, qh_caps),
            (t_min_term, t_max_term_raw, full_qc_caps, full_qh_caps),
        ]
        if cfg.terminal_mode != "free":
            dp_tiers.append((cfg.t_min_c, cfg.t_max_c, full_qc_caps, full_qh_caps))

        dp_sol: dict[str, Any] | None = None
        last_err: ValueError | None = None
        for tier_tmin, tier_tmax, tier_qc, tier_qh in dp_tiers:
            try:
                dp_sol = _solve_precooling_dp_exact(
                    prices_eur_per_mwh=prices,
                    t_ambient_c=t_amb,
                    dt_hours=dt_seq,
                    c_thermal_kwh_per_k=c_th_total,
                    ua_amb_kw_per_k=cfg.ua_amb,
                    t_init_c=t_lumped_init,
                    t_min_c=tier_tmin,
                    t_max_c=tier_tmax,
                    q_cool_max_kw=tier_qc,
                    q_heat_max_kw=tier_qh,
                    cop_cool=cop_c_seq,
                    cop_heat=cop_h_seq,
                    q_internal_kw=q_int_seq,
                    arrhenius_holding_cost_eur_per_c=h_cost_seq,
                    t_ref_c=_T_REF_C,
                    base_aux_kw=base_aux_seq,
                    terminal_mode="free",
                )
                break
            except ValueError as exc:
                last_err = exc
        if dp_sol is None:
            assert last_err is not None
            raise last_err

        cand_run = _run_two_node_trajectory(
            cfg=cfg,
            prices_eur_per_mwh=prices,
            t_ambient_c=t_amb,
            bess_power_kw=bess_power,
            solar_irradiance_w_m2=solar_irr,
            dt_hours=dt_seq,
            soc_external=soc_ext,
            mode="scheduled",
            sched_q_cool_kw=dp_sol["q_cool_kw"],
            sched_q_heat_kw=dp_sol["q_heat_kw"],
            include_timeseries=include_ts,
        )
        cand_key = (
            not _is_trajectory_feasible(run=cand_run, cfg=cfg),
            float(cand_run["total_tms_and_deg_cost_eur"]),
        )
        if opt_raw is None or cand_key < opt_key:
            opt_raw = cand_run
            opt_key = cand_key
            best_dp_sol = dp_sol
        ref_run = cand_run

    assert opt_raw is not None and best_dp_sol is not None

    # Guarantee feasibility preference & strict cost dominance whenever baseline is feasible
    adopted_baseline = False
    if _is_trajectory_feasible(run=baseline_raw, cfg=cfg):
        base_key = (False, float(baseline_raw["total_tms_and_deg_cost_eur"]))
        if base_key < opt_key:
            opt_raw = baseline_raw
            adopted_baseline = True

    baseline_pub = _strip_internal_keys(baseline_raw)
    opt_pub = _strip_internal_keys(opt_raw)
    if adopted_baseline:
        opt_pub["dp_objective_eur"] = float(opt_pub["total_tms_and_deg_cost_eur"])
        opt_pub["dp_max_thermal_balance_error_c"] = 0.0
        if include_ts:
            opt_pub["dp_target_t_c"] = [
                (
                    cfg.c_cell * baseline_raw["_t_cell_series"][t]
                    + cfg.c_cool * baseline_raw["_t_cool_series"][t]
                )
                / c_th_total
                for t in range(n_steps)
            ]
    else:
        opt_pub["dp_objective_eur"] = float(best_dp_sol["total_objective_eur"])
        opt_pub["dp_max_thermal_balance_error_c"] = float(
            best_dp_sol["max_thermal_balance_error_c"]
        )
        if include_ts:
            opt_pub["dp_target_t_c"] = list(best_dp_sol["t_opt_c"])

    base_total = float(baseline_pub["total_tms_and_deg_cost_eur"])
    opt_total = float(opt_pub["total_tms_and_deg_cost_eur"])
    net_savings = base_total - opt_total
    net_savings_pct = (
        (net_savings / abs(base_total)) * 100.0 if abs(base_total) > 1e-12 else 0.0
    )

    comparison: dict[str, float] = {
        "aux_kwh_saved": float(baseline_pub["tms_aux_kwh"])
        - float(opt_pub["tms_aux_kwh"]),
        "aux_cost_savings_eur": float(baseline_pub["tms_aux_cost_eur"])
        - float(opt_pub["tms_aux_cost_eur"]),
        "degradation_cost_savings_eur": float(baseline_pub["degradation_cost_eur"])
        - float(opt_pub["degradation_cost_eur"]),
        "net_savings_eur": net_savings,
        "net_savings_pct": net_savings_pct,
        "capacity_fade_delta_pct": float(baseline_pub["capacity_fade_pct"])
        - float(opt_pub["capacity_fade_pct"]),
        "net_rte_delta_pct": (
            float(opt_pub["net_rte"]) - float(baseline_pub["net_rte"])
        )
        * 100.0,
    }

    return {
        "inputs_summary": {
            "chemistry": cfg.chemistry_name,
            "tms_architecture": cfg.tms_name,
            "heating_mode": cfg.heating_mode,
            "terminal_temperature_mode": cfg.terminal_mode,
            "n_steps": n_steps,
            "total_hours": total_hours,
            "energy_capacity_kwh": cfg.energy_capacity_kwh,
            "c_cell_kwh_per_k": cfg.c_cell,
            "c_cool_kwh_per_k": cfg.c_cool,
            "ua_cell_cool_kw_per_k": cfg.ua_cc,
            "ua_amb_kw_per_k": cfg.ua_amb,
        },
        "baseline": baseline_pub,
        "optimized": opt_pub,
        "comparison": comparison,
    }
