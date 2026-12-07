"""Deep-doublet geothermal district heating and binary ORC co-generation dispatch engine.

Pure stdlib-only calculation module (dict-in / dict-out, zero DB/IO/network/time
side effects, ``math.fsum`` exclusively, ``mypy --strict`` clean).

Implements:
1. Salinity- and temperature-adjusted geothermal brine thermophysical properties
   (Batzle-Wang density, IAPWS/Sharqawy-aligned specific heat capacity).
2. Wellbore hydraulic pressure drop (static + linear Darcy reservoir resistance +
   quadratic turbulent friction) and cubic Electric Submersible Pump (ESP) power.
3. Multi-year reservoir thermal breakthrough / drawdown (Gringarten analytical
   erfc/erf conduction model and post-breakthrough exponential decay) enforcing
   the silica/calcite scaling reinjection temperature floor.
4. Binary Organic Rankine Cycle (ORC) sensible-brine Carnot-fraction efficiency
   dependent on ambient cooling temperature, parallel and series heat-and-power
   cogeneration modes, condenser cooling parasitics, and direct heat-exchanger +
   optional heat-pump temperature boost when DH supply exceeds brine temperature.
5. Exact ``O(T log T)`` two-heap convex piecewise-linear Bellman dynamic program
   (Slope Trick with scale renormalization and exact ``gamma == 0`` handling)
   co-optimizing TES charge/discharge, brine flow allocation across ORC/DH/series,
   auxiliary boiler/HP dispatch, and electricity spot/negative-price export.
6. Heat-only baseline with exact backward terminal TES feasibility envelope so
   ``optimized_cost <= baseline_cost`` unconditionally, plus LCOH, avoided CO2,
   and exact dispatch-vs-economics parity.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

# ---------------------------------------------------------------------------
# Module-level physical & economic defaults (units noted inline)
# ---------------------------------------------------------------------------
_KELVIN_OFFSET: Final[float] = 273.15
_HOURS_PER_YEAR: Final[float] = 8760.0
_SECONDS_PER_HOUR: Final[float] = 3600.0
_BAR_M3H_TO_KW_DIVISOR: Final[float] = 36.0  # (1/3600 m3/s) * (100 kPa/bar) = 1/36 kW
_KW_PER_MW: Final[float] = 1000.0

_DEFAULT_PRESSURE_MPA: Final[float] = 12.0
_DEFAULT_SALINITY_PPM: Final[float] = 120_000.0
_DEFAULT_PRODUCTION_TEMP_C: Final[float] = 130.0
_DEFAULT_MIN_REINJECTION_TEMP_C: Final[float] = 55.0
_DEFAULT_MAX_FLOW_RATE_M3_H: Final[float] = 220.0
_DEFAULT_STATIC_DP_BAR: Final[float] = 8.0
_DEFAULT_RESERVOIR_RES_BAR_PER_M3_H: Final[float] = 0.12
_DEFAULT_FRICTION_COEFF_BAR_PER_M3_H2: Final[float] = 0.00025
_DEFAULT_ESP_EFFICIENCY: Final[float] = 0.68
_DEFAULT_FLOW_SEGMENTS: Final[int] = 8
_DEFAULT_BRINE_VOM_EUR_PER_M3: Final[float] = 0.0

_DEFAULT_ORC_CARNOT_FRACTION: Final[float] = 0.45
_DEFAULT_ORC_CONDENSER_APPROACH_K: Final[float] = 12.0
_DEFAULT_PINCH_POINT_K: Final[float] = 5.0
_DEFAULT_ORC_MAX_EFFICIENCY: Final[float] = 0.22
_DEFAULT_ORC_MIN_BRINE_INLET_C: Final[float] = 70.0
_DEFAULT_ORC_COOLING_PARASITIC_TH_FRACTION: Final[float] = 0.015
_DEFAULT_ORC_VOM_EUR_PER_MWH_E: Final[float] = 3.0

_DEFAULT_DH_SUPPLY_TEMP_C: Final[float] = 85.0
_DEFAULT_DH_RETURN_TEMP_C: Final[float] = 50.0
_DEFAULT_HX_EFFECTIVENESS: Final[float] = 0.98
_DEFAULT_HP_CARNOT_FRACTION: Final[float] = 0.48
_HP_COP_MIN: Final[float] = 1.2
_HP_COP_MAX: Final[float] = 8.0

_DEFAULT_BOILER_MAX_MW_TH: Final[float] = 25.0
_DEFAULT_BOILER_EFFICIENCY: Final[float] = 0.92
_DEFAULT_BOILER_VOM_EUR_PER_MWH_TH: Final[float] = 1.5
_DEFAULT_AUX_HP_MAX_MW_TH: Final[float] = 0.0
_DEFAULT_AUX_HP_COP: Final[float] = 3.2
_DEFAULT_AUX_HP_VOM_EUR_PER_MWH_TH: Final[float] = 1.0

_DEFAULT_TES_CAPACITY_MWH_TH: Final[float] = 40.0
_DEFAULT_TES_MIN_SOC_MWH_TH: Final[float] = 0.0
_DEFAULT_TES_INITIAL_SOC_MWH_TH: Final[float] = 0.0
_DEFAULT_TES_MAX_CHARGE_MW_TH: Final[float] = 15.0
_DEFAULT_TES_MAX_DISCHARGE_MW_TH: Final[float] = 15.0
_DEFAULT_TES_EFFICIENCY: Final[float] = 0.96
_DEFAULT_TES_STANDBY_LOSS_PER_HOUR: Final[float] = 0.002
_DEFAULT_TES_THROUGHPUT_COST_EUR_PER_MWH_TH: Final[float] = 0.0

_DEFAULT_GAS_PRICE_EUR_PER_MWH: Final[float] = 45.0
_DEFAULT_CARBON_PRICE_EUR_PER_TCO2: Final[float] = 85.0
_DEFAULT_GRID_IMPORT_FEE_EUR_PER_MWH: Final[float] = 0.0
_DEFAULT_GAS_EF_TCO2_PER_MWH_TH: Final[float] = 0.202
_DEFAULT_GRID_EF_TCO2_PER_MWH_E: Final[float] = 0.28
_DEFAULT_CAPEX_EUR: Final[float] = 28_000_000.0
_DEFAULT_FIXED_OM_EUR_PER_YEAR: Final[float] = 950_000.0
_DEFAULT_DISCOUNT_RATE: Final[float] = 0.06
_DEFAULT_PROJECT_LIFETIME_YEARS: Final[int] = 30

_DEFAULT_ROCK_VOL_HEAT_CAP_KJ_M3_K: Final[float] = 2400.0
_DEFAULT_THERMAL_DISPERSION_YEARS: Final[float] = 8.0
_DEFAULT_DECAY_TIME_CONSTANT_YEARS: Final[float] = 15.0

_RENORM_SCALE_THRESHOLD: Final[float] = 1e-100
_DEAD_WIDTH_THRESHOLD: Final[float] = 1e-300
_MAX_RESCALE_MAGNITUDE: Final[float] = 1e150
_FEASIBILITY_TOL: Final[float] = 1e-9

CogenerationMode = Literal["parallel", "series"]
DrawdownModel = Literal["gringarten", "exponential"]
TrancheKind = Literal[
    "seg_base_to_dh",
    "seg_base_to_ser",
    "seg_ser_to_dh",
    "aux_hp",
    "aux_boiler",
]


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_finite_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {result}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {result}")
    return result


def _require_int(
    value: object,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_series(
    value: object,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strictly_positive=strictly_positive,
            )
        )
    return tuple(out)


def _resolve_series_or_scalar(
    value: object,
    name: str,
    horizon: int,
    *,
    default: float,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> tuple[float, ...]:
    if value is None:
        val = _require_finite_float(
            default,
            name,
            min_value=min_value,
            max_value=max_value,
            strictly_positive=strictly_positive,
        )
        return (val,) * horizon
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return _require_series(
            value,
            name,
            expected_len=horizon,
            min_value=min_value,
            max_value=max_value,
            strictly_positive=strictly_positive,
        )
    val = _require_finite_float(
        value,
        name,
        min_value=min_value,
        max_value=max_value,
        strictly_positive=strictly_positive,
    )
    return (val,) * horizon


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


# ---------------------------------------------------------------------------
# Internal typed configuration & physics records
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _DoubletConfig:
    production_temp_c: float
    min_reinjection_temp_c: float
    max_flow_rate_m3_h: float
    salinity_ppm: float
    pressure_mpa: float
    static_pressure_drop_bar: float
    reservoir_resistance_bar_per_m3_h: float
    friction_coeff_bar_per_m3_h2: float
    esp_efficiency: float
    flow_segments: int
    brine_vom_eur_per_m3: float


@dataclass(frozen=True)
class _OrcConfig:
    enabled: bool
    cogeneration_mode: CogenerationMode
    carnot_fraction: float
    condenser_approach_k: float
    pinch_point_k: float
    max_efficiency: float
    min_brine_inlet_c: float
    cooling_parasitic_th_fraction: float
    vom_eur_per_mwh_e: float


@dataclass(frozen=True)
class _DistrictHeatingConfig:
    hx_effectiveness: float
    hp_boost_enabled: bool
    hp_carnot_fraction: float


@dataclass(frozen=True)
class _AuxiliaryConfig:
    boiler_max_mw_th: float
    boiler_efficiency: float
    boiler_vom_eur_per_mwh_th: float
    aux_hp_max_mw_th: float
    aux_hp_cop: float
    aux_hp_vom_eur_per_mwh_th: float


@dataclass(frozen=True)
class _TesConfig:
    capacity_mwh_th: float
    min_soc_mwh_th: float
    initial_soc_mwh_th: float
    terminal_min_soc_mwh_th: float
    terminal_max_soc_mwh_th: float
    max_charge_mw_th: float
    max_discharge_mw_th: float
    charge_efficiency: float
    discharge_efficiency: float
    standby_loss_per_hour: float
    throughput_cost_eur_per_mwh_th: float


@dataclass(frozen=True)
class _EconomicsConfig:
    gas_price_eur_per_mwh: float
    carbon_price_eur_per_tco2: float
    grid_import_fee_eur_per_mwh: float
    gas_emission_factor_tco2_per_mwh_th: float
    grid_emission_factor_tco2_per_mwh_e: float
    capex_eur: float
    fixed_om_eur_per_year: float
    discount_rate: float
    project_lifetime_years: int


@dataclass(frozen=True)
class _UnitDhPerformance:
    heat_mw_per_m3_h: float
    hp_elec_mw_per_m3_h: float
    brine_out_c: float
    direct_hx_fraction: float
    hp_boost_active: bool
    hp_boost_cop: float


@dataclass(frozen=True)
class _UnitOrcPerformance:
    gross_elec_mw_per_m3_h: float
    cooling_elec_mw_per_m3_h: float
    net_elec_mw_per_m3_h: float
    thermal_input_mw_per_m3_h: float
    carnot_efficiency: float
    electrical_efficiency: float
    brine_out_c: float


@dataclass(frozen=True)
class _FlowSegment:
    index: int
    delta_q_m3_h: float
    esp_mw_per_m3_h: float


@dataclass(frozen=True)
class _Tranche:
    kind: TrancheKind
    segment_index: int  # -1 for aux_hp / aux_boiler
    capacity_mwh_th: float
    marginal_cost_eur_per_mwh_th: float
    heat_per_m3_h_mw: float  # heat gained per m3/h shifted (0 for aux)


@dataclass(frozen=True)
class _StepSupplyModel:
    dt_hours: float
    electricity_price_eur_per_mwh: float
    gas_price_eur_per_mwh: float
    esp_grid_price_eur_per_mwh: float
    hp_grid_price_eur_per_mwh: float
    dh_heat_mw_per_m3_h: float
    dh_hp_elec_mw_per_m3_h: float
    dh_brine_out_c: float
    orc_gross_mw_per_m3_h: float
    orc_cool_mw_per_m3_h: float
    orc_net_mw_per_m3_h: float
    orc_brine_out_c: float
    ser_heat_mw_per_m3_h: float
    ser_hp_elec_mw_per_m3_h: float
    ser_dh_brine_out_c: float
    ser_orc_gross_mw_per_m3_h: float
    ser_orc_cool_mw_per_m3_h: float
    ser_orc_net_mw_per_m3_h: float
    segments: tuple[_FlowSegment, ...]
    seg_base_is_orc: tuple[bool, ...]
    seg_cost_idle_eur_per_m3_h: tuple[float, ...]
    seg_cost_orc_eur_per_m3_h: tuple[float, ...]
    seg_cost_ser_eur_per_m3_h: tuple[float, ...]
    seg_cost_dh_eur_per_m3_h: tuple[float, ...]
    base_cost_eur: float
    tranches: tuple[_Tranche, ...]  # sorted by ascending marginal cost
    max_supply_mwh_th: float
    aux_boiler_fuel_cost_per_mwh_th: float
    aux_boiler_carbon_cost_per_mwh_th: float
    aux_boiler_vom_per_mwh_th: float
    aux_boiler_total_cost_per_mwh_th: float
    aux_boiler_cap_mwh_th: float
    aux_hp_elec_cost_per_mwh_th: float
    aux_hp_vom_per_mwh_th: float
    aux_hp_total_cost_per_mwh_th: float
    aux_hp_cap_mwh_th: float
    aux_hp_cop: float
    brine_vom_eur_per_m3: float
    orc_vom_eur_per_mwh_e: float
    grid_import_fee_eur_per_mwh: float
    min_reinjection_temp_c: float


@dataclass(frozen=True)
class _StepDispatch:
    dt_hours: float
    tes_charge_mwh_th: float
    tes_discharge_mwh_th: float
    brine_flow_dh_m3_h: float
    brine_flow_orc_m3_h: float
    brine_flow_series_m3_h: float
    brine_flow_total_m3_h: float
    geothermal_direct_heat_mwh_th: float
    geothermal_series_heat_mwh_th: float
    aux_boiler_heat_mwh_th: float
    aux_hp_heat_mwh_th: float
    orc_gross_mwh_e: float
    orc_cooling_mwh_e: float
    esp_mwh_e: float
    hp_boost_mwh_e: float
    aux_hp_mwh_e: float
    net_electricity_mwh_e: float
    reinjection_temp_c: float
    # Exact itemized economics (sum == step_cost_eur)
    net_electricity_cost_eur: float  # positive = net cost, negative = net revenue
    orc_gross_export_revenue_eur: float
    esp_and_hp_electricity_cost_eur: float
    aux_hp_electricity_cost_eur: float
    aux_hp_vom_cost_eur: float
    aux_boiler_fuel_cost_eur: float
    aux_boiler_carbon_cost_eur: float
    aux_boiler_vom_cost_eur: float
    brine_vom_cost_eur: float
    orc_vom_cost_eur: float
    tes_throughput_cost_eur: float
    step_cost_eur: float


# ---------------------------------------------------------------------------
# 1. Brine Thermophysical Properties
# ---------------------------------------------------------------------------
def compute_brine_properties(params: Mapping[str, object]) -> dict[str, float]:
    """Compute salinity- and temperature-adjusted geothermal brine properties.

    Uses the Batzle & Wang (1992) pressurized liquid water + NaCl salinity density
    correlation and an IAPWS-95 / NaCl-depression specific heat capacity correlation
    valid across 5-250 °C and 0-350,000 ppm TDS.

    Args:
        params: Mapping with keys:
            - ``temperature_c`` (float, required): Brine temperature [°C], in [5, 250].
            - ``salinity_ppm`` (float, optional): Total dissolved solids [ppm = mg/kg],
              in [0, 350_000]. Default 0.0.
            - ``pressure_mpa`` (float, optional): Fluid pressure [MPa], in [0.1, 60.0].
              Default 12.0.

    Returns:
        Dict with ``temperature_c``, ``salinity_ppm``, ``salinity_mass_fraction``,
        ``pressure_mpa``, ``density_kg_m3``, ``specific_heat_kj_kg_k``,
        ``volumetric_heat_capacity_kj_m3_k``, ``volumetric_heat_capacity_kwh_m3_k``.
    """
    cfg = _require_mapping(params, "params")
    if "temperature_c" not in cfg:
        raise ValueError("temperature_c is required")
    temp_c = _require_finite_float(
        cfg["temperature_c"], "temperature_c", min_value=5.0, max_value=250.0
    )
    salinity_ppm = _require_finite_float(
        cfg.get("salinity_ppm", 0.0),
        "salinity_ppm",
        min_value=0.0,
        max_value=350_000.0,
    )
    pressure_mpa = _require_finite_float(
        cfg.get("pressure_mpa", _DEFAULT_PRESSURE_MPA),
        "pressure_mpa",
        min_value=0.1,
        max_value=60.0,
    )

    density_kg_m3, cp_kj_kg_k = _brine_density_and_cp(
        temp_c, salinity_ppm, pressure_mpa
    )
    vol_kj_m3_k = density_kg_m3 * cp_kj_kg_k
    vol_kwh_m3_k = vol_kj_m3_k / _SECONDS_PER_HOUR

    return {
        "temperature_c": temp_c,
        "salinity_ppm": salinity_ppm,
        "salinity_mass_fraction": salinity_ppm * 1e-6,
        "pressure_mpa": pressure_mpa,
        "density_kg_m3": density_kg_m3,
        "specific_heat_kj_kg_k": cp_kj_kg_k,
        "volumetric_heat_capacity_kj_m3_k": vol_kj_m3_k,
        "volumetric_heat_capacity_kwh_m3_k": vol_kwh_m3_k,
    }


def _brine_density_and_cp(
    temp_c: float,
    salinity_ppm: float,
    pressure_mpa: float,
) -> tuple[float, float]:
    """Pure internal kernel for brine density [kg/m3] and cp [kJ/(kg·K)]."""
    t = temp_c
    p = pressure_mpa
    s = salinity_ppm * 1e-6

    # Batzle & Wang (1992) Eq. 27a: pure water density [g/cm3]
    rho_w_g_cm3 = 1.0 + 1e-6 * math.fsum(
        (
            -80.0 * t,
            -3.3 * t * t,
            0.00175 * t * t * t,
            489.0 * p,
            -2.0 * t * p,
            0.016 * t * t * p,
            -1.3e-5 * t * t * t * p,
            -0.333 * p * p,
            -0.002 * t * p * p,
        )
    )
    # Batzle & Wang (1992) Eq. 27b: dissolved salt density increment [g/cm3]
    inner_t = math.fsum((80.0, 3.0 * t, -3300.0 * s, -13.0 * p, 47.0 * p * s))
    delta_rho_g_cm3 = s * math.fsum(
        (
            0.668,
            0.44 * s,
            1e-6 * math.fsum((300.0 * p, -2400.0 * p * s, t * inner_t)),
        )
    )
    density_kg_m3 = 1000.0 * (rho_w_g_cm3 + delta_rho_g_cm3)

    # Pure liquid water specific heat [kJ/(kg·K)], calibrated to IAPWS-95 over 5-250 °C
    dt_ref = t - 35.0
    pos_dt = dt_ref if dt_ref > 0.0 else 0.0
    cp_water = math.fsum(
        (
            4.180,
            4.0e-6 * dt_ref * dt_ref,
            5.0e-8 * pos_dt * pos_dt * pos_dt,
        )
    )
    # Salinity depression factor (monotonically decreasing for s in [0, 0.35])
    salinity_factor = math.fsum((1.0, -1.19 * s, 0.72 * s * s))
    cp_kj_kg_k = cp_water * salinity_factor
    return density_kg_m3, cp_kj_kg_k


# ---------------------------------------------------------------------------
# 2. Wellbore Hydraulics & ESP Parasitic Power
# ---------------------------------------------------------------------------
def compute_wellbore_hydraulics(params: Mapping[str, object]) -> dict[str, float]:
    """Compute wellbore hydraulic pressure drop and cubic ESP pumping power.

    Models ``DeltaP(Q) = DeltaP_static + k_res * Q + k_fric * Q^2`` [bar] and
    ``P_ESP(Q) = Q * DeltaP(Q) / (36.0 * eta_pump)`` [kW].

    Args:
        params: Mapping with keys:
            - ``flow_rate_m3_h`` (float, required): Volumetric flow rate [m3/h], >= 0.
            - ``static_pressure_drop_bar`` (float, optional): Static head + wellhead
              backpressure [bar], >= 0. Default 8.0.
            - ``reservoir_resistance_bar_per_m3_h`` (float, optional): Linear Darcy
              drawdown/injectivity resistance [bar/(m3/h)], >= 0. Default 0.12.
            - ``friction_coeff_bar_per_m3_h2`` (float, optional): Quadratic wellbore +
              surface piping friction coefficient [bar/(m3/h)^2], >= 0. Default 0.00025.
            - ``esp_efficiency`` (float, optional): Combined pump/motor/VFD efficiency
              in (0, 1]. Default 0.68.

    Returns:
        Dict with flow rates, pressure drop components [bar], hydraulic and ESP
        power [kW and MW], marginal ESP power [kW/(m3/h)], and specific pumping
        energy [kWh/m3].
    """
    cfg = _require_mapping(params, "params")
    if "flow_rate_m3_h" not in cfg:
        raise ValueError("flow_rate_m3_h is required")
    q = _require_finite_float(cfg["flow_rate_m3_h"], "flow_rate_m3_h", min_value=0.0)
    dp_static = _require_finite_float(
        cfg.get("static_pressure_drop_bar", _DEFAULT_STATIC_DP_BAR),
        "static_pressure_drop_bar",
        min_value=0.0,
    )
    k_res = _require_finite_float(
        cfg.get(
            "reservoir_resistance_bar_per_m3_h", _DEFAULT_RESERVOIR_RES_BAR_PER_M3_H
        ),
        "reservoir_resistance_bar_per_m3_h",
        min_value=0.0,
    )
    k_fric = _require_finite_float(
        cfg.get("friction_coeff_bar_per_m3_h2", _DEFAULT_FRICTION_COEFF_BAR_PER_M3_H2),
        "friction_coeff_bar_per_m3_h2",
        min_value=0.0,
    )
    esp_eff = _require_finite_float(
        cfg.get("esp_efficiency", _DEFAULT_ESP_EFFICIENCY),
        "esp_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )

    dp_res = k_res * q
    dp_fric = k_fric * q * q
    dp_total = math.fsum((dp_static, dp_res, dp_fric))

    hyd_kw = (q * dp_total) / _BAR_M3H_TO_KW_DIVISOR
    esp_kw = hyd_kw / esp_eff
    esp_mw = esp_kw / _KW_PER_MW
    marginal_esp_kw = math.fsum((dp_static, 2.0 * dp_res, 3.0 * dp_fric)) / (
        _BAR_M3H_TO_KW_DIVISOR * esp_eff
    )
    specific_kwh_m3 = esp_kw / q if q > 0.0 else 0.0

    return {
        "flow_rate_m3_h": q,
        "flow_rate_m3_s": q / _SECONDS_PER_HOUR,
        "static_pressure_drop_bar": dp_static,
        "reservoir_pressure_drop_bar": dp_res,
        "friction_pressure_drop_bar": dp_fric,
        "total_pressure_drop_bar": dp_total,
        "hydraulic_power_kw": hyd_kw,
        "esp_power_kw": esp_kw,
        "esp_power_mw": esp_mw,
        "marginal_esp_power_kw_per_m3_h": marginal_esp_kw,
        "specific_pumping_energy_kwh_per_m3": specific_kwh_m3,
    }


def _esp_power_mw(
    q_m3_h: float,
    dp_static_bar: float,
    k_res: float,
    k_fric: float,
    esp_efficiency: float,
) -> float:
    if q_m3_h <= 0.0:
        return 0.0
    dp_total = math.fsum((dp_static_bar, k_res * q_m3_h, k_fric * q_m3_h * q_m3_h))
    return (q_m3_h * dp_total) / (_BAR_M3H_TO_KW_DIVISOR * _KW_PER_MW * esp_efficiency)


# ---------------------------------------------------------------------------
# 3. Multi-Year Reservoir Thermal Breakthrough / Drawdown Model
# ---------------------------------------------------------------------------
def compute_reservoir_drawdown(params: Mapping[str, object]) -> dict[str, object]:
    """Compute multi-year doublet production temperature drawdown trajectory.

    Enforces the silica-scaling reinjection floor ``reinjection_temp_c >= min_reinjection_temp_c``.
    Supports:
    - ``"gringarten"``: Constant production temperature up to breakthrough year
      ``t_bt``, followed by Lauwerier/Gringarten analytical error-function decay
      ``T(t) = T_inj + (T_0 - T_inj) * erf(sqrt(tau_disp / (t - t_bt)))``.
    - ``"exponential"``: Constant up to ``t_bt``, followed by exponential cold-front
      decay ``T(t) = T_inj + (T_0 - T_inj) * exp(-(t - t_bt) / tau_decay)``.

    Args:
        params: Mapping with keys:
            - ``initial_production_temp_c`` (float, required): Initial wellhead temp [°C].
            - ``reinjection_temp_c`` (float, required): Reinjection temp [°C].
            - ``min_reinjection_temp_c`` (float, optional): Silica scaling floor [°C].
              Default 55.0. Must satisfy ``reinjection_temp_c >= min_reinjection_temp_c``.
            - ``horizon_years`` (int, optional): Simulation horizon [years], >= 1. Default 30.
            - ``model`` (str, optional): ``"gringarten"`` or ``"exponential"``. Default ``"gringarten"``.
            - ``breakthrough_year`` (float, optional): Explicit thermal breakthrough [years] > 0.
              If omitted, computed from doublet geometry (``well_spacing_m``,
              ``aquifer_thickness_m``, ``nominal_flow_rate_m3_h``,
              ``rock_volumetric_heat_capacity_kj_m3_k``, ``salinity_ppm``, ``pressure_mpa``).
            - ``thermal_dispersion_years`` (float, optional): Gringarten replenishment
              time constant [years] > 0. Default 8.0.
            - ``decay_time_constant_years`` (float, optional): Exponential decay time
              constant [years] > 0. Default 15.0.

    Returns:
        Dict with yearly trajectory arrays and end-of-life summary metrics.
    """
    cfg = _require_mapping(params, "params")
    if "initial_production_temp_c" not in cfg:
        raise ValueError("initial_production_temp_c is required")
    if "reinjection_temp_c" not in cfg:
        raise ValueError("reinjection_temp_c is required")

    t_prod_0 = _require_finite_float(
        cfg["initial_production_temp_c"],
        "initial_production_temp_c",
        min_value=10.0,
        max_value=250.0,
    )
    t_inj_min = _require_finite_float(
        cfg.get("min_reinjection_temp_c", _DEFAULT_MIN_REINJECTION_TEMP_C),
        "min_reinjection_temp_c",
        min_value=5.0,
        max_value=240.0,
    )
    t_inj = _require_finite_float(
        cfg["reinjection_temp_c"],
        "reinjection_temp_c",
        min_value=5.0,
        max_value=245.0,
    )
    if t_inj < t_inj_min:
        raise ValueError(
            f"reinjection_temp_c ({t_inj}) violates silica scaling floor "
            f"min_reinjection_temp_c ({t_inj_min})"
        )
    if t_prod_0 <= t_inj:
        raise ValueError(
            f"initial_production_temp_c ({t_prod_0}) must exceed reinjection_temp_c ({t_inj})"
        )

    horizon_years = _require_int(
        cfg.get("horizon_years", _DEFAULT_PROJECT_LIFETIME_YEARS),
        "horizon_years",
        min_value=1,
        max_value=200,
    )
    raw_model = cfg.get("model", "gringarten")
    if raw_model not in ("gringarten", "exponential"):
        raise ValueError(
            f"model must be 'gringarten' or 'exponential', got {raw_model!r}"
        )
    model: DrawdownModel = raw_model

    if "breakthrough_year" in cfg and cfg["breakthrough_year"] is not None:
        t_bt = _require_finite_float(
            cfg["breakthrough_year"],
            "breakthrough_year",
            strictly_positive=True,
        )
    else:
        spacing_m = _require_finite_float(
            cfg.get("well_spacing_m", 1200.0),
            "well_spacing_m",
            strictly_positive=True,
        )
        thickness_m = _require_finite_float(
            cfg.get("aquifer_thickness_m", 60.0),
            "aquifer_thickness_m",
            strictly_positive=True,
        )
        nom_flow_m3_h = _require_finite_float(
            cfg.get("nominal_flow_rate_m3_h", _DEFAULT_MAX_FLOW_RATE_M3_H),
            "nominal_flow_rate_m3_h",
            strictly_positive=True,
        )
        rock_vol_cap = _require_finite_float(
            cfg.get(
                "rock_volumetric_heat_capacity_kj_m3_k",
                _DEFAULT_ROCK_VOL_HEAT_CAP_KJ_M3_K,
            ),
            "rock_volumetric_heat_capacity_kj_m3_k",
            strictly_positive=True,
        )
        salinity_ppm = _require_finite_float(
            cfg.get("salinity_ppm", _DEFAULT_SALINITY_PPM),
            "salinity_ppm",
            min_value=0.0,
            max_value=350_000.0,
        )
        pressure_mpa = _require_finite_float(
            cfg.get("pressure_mpa", _DEFAULT_PRESSURE_MPA),
            "pressure_mpa",
            min_value=0.1,
            max_value=60.0,
        )
        mean_temp = 0.5 * (t_prod_0 + t_inj)
        rho_b, cp_b = _brine_density_and_cp(mean_temp, salinity_ppm, pressure_mpa)
        brine_vol_cap = rho_b * cp_b
        q_annual_m3 = nom_flow_m3_h * _HOURS_PER_YEAR
        # Gringarten (1978) doublet thermal breakthrough time [years]
        t_bt = (
            (math.pi / 3.0)
            * (rock_vol_cap / brine_vol_cap)
            * (spacing_m * spacing_m * thickness_m / q_annual_m3)
        )

    tau_disp = _require_finite_float(
        cfg.get("thermal_dispersion_years", _DEFAULT_THERMAL_DISPERSION_YEARS),
        "thermal_dispersion_years",
        strictly_positive=True,
    )
    tau_decay = _require_finite_float(
        cfg.get("decay_time_constant_years", _DEFAULT_DECAY_TIME_CONSTANT_YEARS),
        "decay_time_constant_years",
        strictly_positive=True,
    )

    dt_initial = t_prod_0 - t_inj
    years: list[int] = []
    temps: list[float] = []
    drops: list[float] = []
    rel_caps: list[float] = []

    for year in range(horizon_years + 1):
        years.append(year)
        if float(year) <= t_bt:
            dimless = 1.0
        else:
            excess = float(year) - t_bt
            if model == "gringarten":
                dimless = math.erf(math.sqrt(tau_disp / excess))
            else:
                dimless = math.exp(-excess / tau_decay)
        t_y = t_inj + dt_initial * dimless
        temps.append(t_y)
        drops.append(t_prod_0 - t_y)
        rel_caps.append(dimless)

    eol_temp = temps[-1]
    eol_drop = t_prod_0 - eol_temp
    loss_pct = (1.0 - rel_caps[-1]) * 100.0

    return {
        "model": model,
        "breakthrough_year": t_bt,
        "initial_production_temp_c": t_prod_0,
        "reinjection_temp_c": t_inj,
        "min_reinjection_temp_c": t_inj_min,
        "years": years,
        "production_temp_c": temps,
        "cumulative_temp_drop_c": drops,
        "relative_thermal_capacity": rel_caps,
        "end_of_life_temp_c": eol_temp,
        "end_of_life_temp_drop_c": eol_drop,
        "thermal_power_loss_pct": loss_pct,
    }


# ---------------------------------------------------------------------------
# 4. Binary ORC & Direct DH / Heat-Pump Boost Physics
# ---------------------------------------------------------------------------
def _compute_orc_unit_performance(
    t_brine_in_c: float,
    t_brine_out_floor_c: float,
    t_ambient_c: float,
    alpha_th_mw_per_m3_h_k: float,
    carnot_fraction: float,
    condenser_approach_k: float,
    pinch_point_k: float,
    max_efficiency: float,
    min_brine_inlet_c: float,
    cooling_parasitic_th_fraction: float,
    spot_price_eur_per_mwh: float | None = None,
    orc_vom_eur_per_mwh_e: float = 0.0,
) -> _UnitOrcPerformance:
    """Compute binary ORC electrical output per m3/h of brine over sensible cooling."""
    if t_brine_in_c < min_brine_inlet_c:
        return _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)

    t_sink_k = t_ambient_c + condenser_approach_k + _KELVIN_OFFSET
    # Optimal evaporator exit temp where marginal net ORC power (or revenue - VOM) hits zero
    eff_cool_ratio = cooling_parasitic_th_fraction / (
        1.0 + cooling_parasitic_th_fraction
    )
    if (
        spot_price_eur_per_mwh is not None
        and spot_price_eur_per_mwh > 0.0
        and orc_vom_eur_per_mwh_e > 0.0
    ):
        net_marg_denom = (
            spot_price_eur_per_mwh * (1.0 + cooling_parasitic_th_fraction)
            - orc_vom_eur_per_mwh_e
        )
        if net_marg_denom <= 0.0:
            return _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)
        eff_cool_ratio = max(
            eff_cool_ratio,
            (spot_price_eur_per_mwh * cooling_parasitic_th_fraction) / net_marg_denom,
        )
    denom_opt = 1.0 - eff_cool_ratio / carnot_fraction
    if denom_opt <= 0.0:
        return _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)
    t_opt_out_c = (t_sink_k / denom_opt) - _KELVIN_OFFSET

    t_cond_pinch_c = t_ambient_c + condenser_approach_k + pinch_point_k
    t_out_c = max(t_brine_out_floor_c, t_cond_pinch_c, t_opt_out_c)
    if t_brine_in_c <= t_out_c:
        return _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)

    t_in_k = t_brine_in_c + _KELVIN_OFFSET
    t_out_k = t_out_c + _KELVIN_OFFSET
    t_lm_k = (t_in_k - t_out_k) / math.log(t_in_k / t_out_k)
    eta_carnot = max(0.0, 1.0 - t_sink_k / t_lm_k)
    eta_orc = _clamp(carnot_fraction * eta_carnot, 0.0, max_efficiency)

    q_th_per_m3_h = alpha_th_mw_per_m3_h_k * (t_brine_in_c - t_out_c)
    gross_mw = eta_orc * q_th_per_m3_h
    cool_mw = cooling_parasitic_th_fraction * (1.0 - eta_orc) * q_th_per_m3_h
    net_mw = gross_mw - cool_mw
    if net_mw <= 0.0:
        return _UnitOrcPerformance(
            0.0, 0.0, 0.0, 0.0, eta_carnot, eta_orc, t_brine_in_c
        )

    return _UnitOrcPerformance(
        gross_elec_mw_per_m3_h=gross_mw,
        cooling_elec_mw_per_m3_h=cool_mw,
        net_elec_mw_per_m3_h=net_mw,
        thermal_input_mw_per_m3_h=q_th_per_m3_h,
        carnot_efficiency=eta_carnot,
        electrical_efficiency=eta_orc,
        brine_out_c=t_out_c,
    )


def _compute_dh_unit_performance(
    t_brine_in_c: float,
    t_inj_min_c: float,
    t_dh_supply_c: float,
    t_dh_return_c: float,
    alpha_th_mw_per_m3_h_k: float,
    pinch_point_k: float,
    hx_effectiveness: float,
    hp_boost_enabled: bool,
    hp_carnot_fraction: float,
) -> _UnitDhPerformance:
    """Compute DH heat delivery and optional HP boost electricity per m3/h of brine."""
    if t_brine_in_c <= t_inj_min_c:
        return _UnitDhPerformance(0.0, 0.0, t_brine_in_c, 0.0, False, 0.0)

    t_direct_out_c = max(t_inj_min_c, t_dh_return_c + pinch_point_k)
    if t_brine_in_c >= t_dh_supply_c + pinch_point_k:
        # Pure direct heat-exchanger extraction; no HP boost needed
        if t_brine_in_c <= t_direct_out_c:
            return _UnitDhPerformance(0.0, 0.0, t_brine_in_c, 1.0, False, 0.0)
        q_brine = alpha_th_mw_per_m3_h_k * (t_brine_in_c - t_direct_out_c)
        return _UnitDhPerformance(
            heat_mw_per_m3_h=hx_effectiveness * q_brine,
            hp_elec_mw_per_m3_h=0.0,
            brine_out_c=t_direct_out_c,
            direct_hx_fraction=1.0,
            hp_boost_active=False,
            hp_boost_cop=0.0,
        )

    # Brine is below DH supply + pinch: requires heat-pump boost
    if not hp_boost_enabled:
        return _UnitDhPerformance(0.0, 0.0, t_brine_in_c, 0.0, False, 0.0)

    dh_span = t_dh_supply_c - t_dh_return_c
    f_direct = _clamp(
        (t_brine_in_c - pinch_point_k - t_dh_return_c) / dh_span,
        0.0,
        1.0,
    )
    # Booster HP evaporator draws brine down to silica floor t_inj_min_c
    t_evap_k = 0.5 * (t_brine_in_c + t_inj_min_c) - pinch_point_k + _KELVIN_OFFSET
    t_cond_k = t_dh_supply_c + pinch_point_k + _KELVIN_OFFSET
    delta_t_lift = max(1.0, t_cond_k - t_evap_k)
    cop_boost = _clamp(
        hp_carnot_fraction * (t_cond_k / delta_t_lift), _HP_COP_MIN, _HP_COP_MAX
    )

    # First-law balance per unit DH heat:
    #   b_dh = f_direct / eta_hx + (1 - f_direct) * (COP - 1) / COP
    #   e_hp = (1 - f_direct) / COP
    brine_per_dh = (f_direct / hx_effectiveness) + (1.0 - f_direct) * (
        (cop_boost - 1.0) / cop_boost
    )
    elec_per_dh = (1.0 - f_direct) / cop_boost
    q_brine_avail = alpha_th_mw_per_m3_h_k * (t_brine_in_c - t_inj_min_c)
    dh_heat_mw = q_brine_avail / brine_per_dh
    hp_elec_mw = dh_heat_mw * elec_per_dh

    return _UnitDhPerformance(
        heat_mw_per_m3_h=dh_heat_mw,
        hp_elec_mw_per_m3_h=hp_elec_mw,
        brine_out_c=t_inj_min_c,
        direct_hx_fraction=f_direct,
        hp_boost_active=True,
        hp_boost_cop=cop_boost,
    )


def compute_orc_and_dh_performance(params: Mapping[str, object]) -> dict[str, object]:
    """Evaluate single-operating-point geothermal doublet + binary ORC + DH physics.

    Supports both ``"parallel"`` (flow split between ORC and DH branches) and
    ``"series"`` (high-T brine drives upstream ORC then cascades to downstream DH)
    cogeneration modes, enforcing ``reinjection_temp_c >= t_inj_min_c``.

    Args:
        params: Mapping of operating temperatures [°C], salinity [ppm], flow rate
            [m3/h], ORC flow fraction (for parallel mode), cogeneration mode,
            and wellbore/ORC/DH parameters.

    Returns:
        Dict of thermodynamic efficiencies, branch temperatures, thermal/electrical
        outputs [MW], parasitics, and overall CHP efficiency.
    """
    cfg = _require_mapping(params, "params")
    flow_m3_h = _require_finite_float(
        cfg.get("flow_rate_m3_h", _DEFAULT_MAX_FLOW_RATE_M3_H),
        "flow_rate_m3_h",
        min_value=0.0,
    )
    raw_mode = cfg.get("cogeneration_mode", "parallel")
    if raw_mode not in ("parallel", "series"):
        raise ValueError(
            f"cogeneration_mode must be 'parallel' or 'series', got {raw_mode!r}"
        )
    mode: CogenerationMode = raw_mode
    orc_flow_frac = _require_finite_float(
        cfg.get("orc_flow_fraction", 0.5),
        "orc_flow_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    t_brine_in = _require_finite_float(
        cfg.get("t_brine_in_c", _DEFAULT_PRODUCTION_TEMP_C),
        "t_brine_in_c",
        min_value=10.0,
        max_value=250.0,
    )
    t_inj_min = _require_finite_float(
        cfg.get("t_inj_min_c", _DEFAULT_MIN_REINJECTION_TEMP_C),
        "t_inj_min_c",
        min_value=5.0,
        max_value=240.0,
    )
    t_ambient = _require_finite_float(
        cfg.get("t_ambient_c", 10.0),
        "t_ambient_c",
        min_value=-50.0,
        max_value=60.0,
    )
    t_dh_supply = _require_finite_float(
        cfg.get("t_dh_supply_c", _DEFAULT_DH_SUPPLY_TEMP_C),
        "t_dh_supply_c",
        min_value=20.0,
        max_value=150.0,
    )
    t_dh_return = _require_finite_float(
        cfg.get("t_dh_return_c", _DEFAULT_DH_RETURN_TEMP_C),
        "t_dh_return_c",
        min_value=10.0,
        max_value=140.0,
    )
    if t_dh_supply <= t_dh_return:
        raise ValueError(
            f"t_dh_supply_c ({t_dh_supply}) must exceed t_dh_return_c ({t_dh_return})"
        )
    salinity_ppm = _require_finite_float(
        cfg.get("salinity_ppm", _DEFAULT_SALINITY_PPM),
        "salinity_ppm",
        min_value=0.0,
        max_value=350_000.0,
    )
    pressure_mpa = _require_finite_float(
        cfg.get("pressure_mpa", _DEFAULT_PRESSURE_MPA),
        "pressure_mpa",
        min_value=0.1,
        max_value=60.0,
    )
    pinch_k = _require_finite_float(
        cfg.get("pinch_point_k", _DEFAULT_PINCH_POINT_K),
        "pinch_point_k",
        strictly_positive=True,
        max_value=30.0,
    )
    orc_carnot_frac = _require_finite_float(
        cfg.get("orc_carnot_fraction", _DEFAULT_ORC_CARNOT_FRACTION),
        "orc_carnot_fraction",
        strictly_positive=True,
        max_value=0.95,
    )
    orc_cond_approach = _require_finite_float(
        cfg.get("orc_condenser_approach_k", _DEFAULT_ORC_CONDENSER_APPROACH_K),
        "orc_condenser_approach_k",
        strictly_positive=True,
        max_value=50.0,
    )
    orc_max_eff = _require_finite_float(
        cfg.get("orc_max_efficiency", _DEFAULT_ORC_MAX_EFFICIENCY),
        "orc_max_efficiency",
        strictly_positive=True,
        max_value=0.6,
    )
    orc_min_inlet = _require_finite_float(
        cfg.get("orc_min_brine_inlet_c", _DEFAULT_ORC_MIN_BRINE_INLET_C),
        "orc_min_brine_inlet_c",
        min_value=30.0,
        max_value=200.0,
    )
    orc_cool_frac = _require_finite_float(
        cfg.get(
            "orc_cooling_parasitic_th_fraction",
            _DEFAULT_ORC_COOLING_PARASITIC_TH_FRACTION,
        ),
        "orc_cooling_parasitic_th_fraction",
        min_value=0.0,
        max_value=0.3,
    )
    hx_eff = _require_finite_float(
        cfg.get("hx_effectiveness", _DEFAULT_HX_EFFECTIVENESS),
        "hx_effectiveness",
        strictly_positive=True,
        max_value=1.0,
    )
    hp_boost_enabled = _require_bool(
        cfg.get("hp_boost_enabled", True), "hp_boost_enabled"
    )
    hp_carnot_frac = _require_finite_float(
        cfg.get("hp_carnot_fraction", _DEFAULT_HP_CARNOT_FRACTION),
        "hp_carnot_fraction",
        strictly_positive=True,
        max_value=0.9,
    )
    dp_static = _require_finite_float(
        cfg.get("static_pressure_drop_bar", _DEFAULT_STATIC_DP_BAR),
        "static_pressure_drop_bar",
        min_value=0.0,
    )
    k_res = _require_finite_float(
        cfg.get(
            "reservoir_resistance_bar_per_m3_h", _DEFAULT_RESERVOIR_RES_BAR_PER_M3_H
        ),
        "reservoir_resistance_bar_per_m3_h",
        min_value=0.0,
    )
    k_fric = _require_finite_float(
        cfg.get("friction_coeff_bar_per_m3_h2", _DEFAULT_FRICTION_COEFF_BAR_PER_M3_H2),
        "friction_coeff_bar_per_m3_h2",
        min_value=0.0,
    )
    esp_eff = _require_finite_float(
        cfg.get("esp_efficiency", _DEFAULT_ESP_EFFICIENCY),
        "esp_efficiency",
        strictly_positive=True,
        max_value=1.0,
    )

    mean_temp_c = _clamp(
        0.5 * (t_brine_in + max(t_inj_min, min(t_brine_in, t_dh_return))), 5.0, 250.0
    )
    rho_b, cp_b = _brine_density_and_cp(mean_temp_c, salinity_ppm, pressure_mpa)
    alpha_th = (rho_b * cp_b) / (_SECONDS_PER_HOUR * _KW_PER_MW)  # MW_th / ((m3/h)*K)

    esp_mw = _esp_power_mw(flow_m3_h, dp_static, k_res, k_fric, esp_eff)

    if mode == "parallel":
        q_orc = flow_m3_h * orc_flow_frac
        q_dh = flow_m3_h * (1.0 - orc_flow_frac)
        orc_unit = _compute_orc_unit_performance(
            t_brine_in_c=t_brine_in,
            t_brine_out_floor_c=t_inj_min,
            t_ambient_c=t_ambient,
            alpha_th_mw_per_m3_h_k=alpha_th,
            carnot_fraction=orc_carnot_frac,
            condenser_approach_k=orc_cond_approach,
            pinch_point_k=pinch_k,
            max_efficiency=orc_max_eff,
            min_brine_inlet_c=orc_min_inlet,
            cooling_parasitic_th_fraction=orc_cool_frac,
        )
        dh_unit = _compute_dh_unit_performance(
            t_brine_in_c=t_brine_in,
            t_inj_min_c=t_inj_min,
            t_dh_supply_c=t_dh_supply,
            t_dh_return_c=t_dh_return,
            alpha_th_mw_per_m3_h_k=alpha_th,
            pinch_point_k=pinch_k,
            hx_effectiveness=hx_eff,
            hp_boost_enabled=hp_boost_enabled,
            hp_carnot_fraction=hp_carnot_frac,
        )
        orc_th_mw = q_orc * orc_unit.thermal_input_mw_per_m3_h
        orc_gross_mw = q_orc * orc_unit.gross_elec_mw_per_m3_h
        orc_cool_mw = q_orc * orc_unit.cooling_elec_mw_per_m3_h
        dh_heat_mw = q_dh * dh_unit.heat_mw_per_m3_h
        hp_elec_mw = q_dh * dh_unit.hp_elec_mw_per_m3_h
        if flow_m3_h > 0.0:
            t_inj = (
                q_orc * orc_unit.brine_out_c + q_dh * dh_unit.brine_out_c
            ) / flow_m3_h
        else:
            t_inj = max(t_inj_min, t_brine_in)
    else:
        # Series cascade: upstream ORC cools T_brine_in -> T_mid, downstream DH cools T_mid -> T_dh_out
        t_mid_floor = max(t_inj_min, t_dh_supply + pinch_k)
        orc_unit = _compute_orc_unit_performance(
            t_brine_in_c=t_brine_in,
            t_brine_out_floor_c=t_mid_floor,
            t_ambient_c=t_ambient,
            alpha_th_mw_per_m3_h_k=alpha_th,
            carnot_fraction=orc_carnot_frac,
            condenser_approach_k=orc_cond_approach,
            pinch_point_k=pinch_k,
            max_efficiency=orc_max_eff,
            min_brine_inlet_c=orc_min_inlet,
            cooling_parasitic_th_fraction=orc_cool_frac,
        )
        t_dh_in = (
            orc_unit.brine_out_c if orc_unit.net_elec_mw_per_m3_h > 0.0 else t_brine_in
        )
        dh_unit = _compute_dh_unit_performance(
            t_brine_in_c=t_dh_in,
            t_inj_min_c=t_inj_min,
            t_dh_supply_c=t_dh_supply,
            t_dh_return_c=t_dh_return,
            alpha_th_mw_per_m3_h_k=alpha_th,
            pinch_point_k=pinch_k,
            hx_effectiveness=hx_eff,
            hp_boost_enabled=hp_boost_enabled,
            hp_carnot_fraction=hp_carnot_frac,
        )
        orc_th_mw = flow_m3_h * orc_unit.thermal_input_mw_per_m3_h
        orc_gross_mw = flow_m3_h * orc_unit.gross_elec_mw_per_m3_h
        orc_cool_mw = flow_m3_h * orc_unit.cooling_elec_mw_per_m3_h
        dh_heat_mw = flow_m3_h * dh_unit.heat_mw_per_m3_h
        hp_elec_mw = flow_m3_h * dh_unit.hp_elec_mw_per_m3_h
        t_inj = dh_unit.brine_out_c if flow_m3_h > 0.0 else max(t_inj_min, t_brine_in)

    brine_th_extracted_mw = (
        alpha_th * flow_m3_h * max(0.0, t_brine_in - t_inj) if flow_m3_h > 0.0 else 0.0
    )
    net_elec_mw = math.fsum((orc_gross_mw, -orc_cool_mw, -esp_mw, -hp_elec_mw))
    total_useful_mw = dh_heat_mw + max(0.0, orc_gross_mw - orc_cool_mw)
    chp_eff = (
        total_useful_mw / (brine_th_extracted_mw + hp_elec_mw)
        if (brine_th_extracted_mw + hp_elec_mw) > 0.0
        else 0.0
    )

    return {
        "cogeneration_mode": mode,
        "brine_density_kg_m3": rho_b,
        "brine_cp_kj_kg_k": cp_b,
        "orc_carnot_efficiency": orc_unit.carnot_efficiency,
        "orc_electrical_efficiency": orc_unit.electrical_efficiency,
        "orc_brine_out_c": orc_unit.brine_out_c,
        "dh_brine_out_c": dh_unit.brine_out_c,
        "reinjection_temp_c": t_inj,
        "reinjection_floor_respected": t_inj >= t_inj_min - 1e-12,
        "hp_boost_active": dh_unit.hp_boost_active,
        "hp_boost_cop": dh_unit.hp_boost_cop,
        "direct_hx_fraction": dh_unit.direct_hx_fraction,
        "brine_thermal_extracted_mw_th": brine_th_extracted_mw,
        "dh_heat_delivered_mw_th": dh_heat_mw,
        "hp_boost_electricity_mw_e": hp_elec_mw,
        "orc_thermal_input_mw_th": orc_th_mw,
        "orc_gross_electricity_mw_e": orc_gross_mw,
        "orc_cooling_parasitic_mw_e": orc_cool_mw,
        "esp_parasitic_mw_e": esp_mw,
        "net_electrical_output_mw_e": net_elec_mw,
        "total_useful_energy_mw": total_useful_mw,
        "overall_chp_efficiency": chp_eff,
    }


# ---------------------------------------------------------------------------
# 5. Multi-Period Supply Model Construction (Exact Convex Lower Envelope)
# ---------------------------------------------------------------------------
def _build_flow_segments(doublet: _DoubletConfig) -> tuple[_FlowSegment, ...]:
    """Discretize convex cubic ESP power curve into K equal-width flow segments."""
    if doublet.max_flow_rate_m3_h <= 0.0:
        return ()
    k_count = doublet.flow_segments
    dq = doublet.max_flow_rate_m3_h / float(k_count)
    segments: list[_FlowSegment] = []
    prev_p = 0.0
    for idx in range(k_count):
        q_hi = dq * float(idx + 1)
        p_hi = _esp_power_mw(
            q_hi,
            doublet.static_pressure_drop_bar,
            doublet.reservoir_resistance_bar_per_m3_h,
            doublet.friction_coeff_bar_per_m3_h2,
            doublet.esp_efficiency,
        )
        slope_mw_per_m3_h = (p_hi - prev_p) / dq
        segments.append(
            _FlowSegment(index=idx, delta_q_m3_h=dq, esp_mw_per_m3_h=slope_mw_per_m3_h)
        )
        prev_p = p_hi
    return tuple(segments)


def _net_mode_electricity_cost_per_m3_h(
    orc_net_mw: float,
    elec_load_mw: float,
    spot_price: float,
    grid_import_fee: float,
) -> float:
    """Convex behind-the-meter electricity cost per m3/h (monotone in elec_load_mw).

    When ``spot_price > 0``: ORC self-supplies load first; net export earns
    ``spot_price`` and net import pays ``spot_price + grid_import_fee``.
    When ``spot_price <= 0``: ORC export incurs negative revenue (positive cost
    ``-spot_price * orc_net_mw``) while pumping/HP import pays
    ``max(0.0, spot_price + grid_import_fee)`` so wellbore friction can never be
    monetized as a paid dump load.
    """
    if spot_price > 0.0:
        if orc_net_mw >= elec_load_mw:
            return -spot_price * (orc_net_mw - elec_load_mw)
        return (spot_price + grid_import_fee) * (elec_load_mw - orc_net_mw)
    import_price = max(0.0, spot_price + grid_import_fee)
    return (-spot_price * orc_net_mw) + (import_price * elec_load_mw)


def _build_step_supply_model(
    *,
    dt_hours: float,
    elec_price: float,
    gas_price: float,
    t_ambient_c: float,
    t_brine_in_c: float,
    t_dh_supply_c: float,
    t_dh_return_c: float,
    doublet: _DoubletConfig,
    orc: _OrcConfig,
    dh: _DistrictHeatingConfig,
    aux: _AuxiliaryConfig,
    econ: _EconomicsConfig,
    segments: tuple[_FlowSegment, ...],
) -> _StepSupplyModel:
    """Build exact convex piecewise-linear supply cost curve g_t(H_t) for step t."""
    mean_t = _clamp(
        0.5
        * (
            t_brine_in_c
            + max(doublet.min_reinjection_temp_c, min(t_brine_in_c, t_dh_return_c))
        ),
        5.0,
        250.0,
    )
    rho_b, cp_b = _brine_density_and_cp(
        mean_t, doublet.salinity_ppm, doublet.pressure_mpa
    )
    alpha_th = (rho_b * cp_b) / (_SECONDS_PER_HOUR * _KW_PER_MW)

    # Direct DH unit performance
    dh_unit = _compute_dh_unit_performance(
        t_brine_in_c=t_brine_in_c,
        t_inj_min_c=doublet.min_reinjection_temp_c,
        t_dh_supply_c=t_dh_supply_c,
        t_dh_return_c=t_dh_return_c,
        alpha_th_mw_per_m3_h_k=alpha_th,
        pinch_point_k=orc.pinch_point_k,
        hx_effectiveness=dh.hx_effectiveness,
        hp_boost_enabled=dh.hp_boost_enabled,
        hp_carnot_fraction=dh.hp_carnot_fraction,
    )

    # Full-range ORC-only unit performance
    if orc.enabled:
        orc_unit = _compute_orc_unit_performance(
            t_brine_in_c=t_brine_in_c,
            t_brine_out_floor_c=doublet.min_reinjection_temp_c,
            t_ambient_c=t_ambient_c,
            alpha_th_mw_per_m3_h_k=alpha_th,
            carnot_fraction=orc.carnot_fraction,
            condenser_approach_k=orc.condenser_approach_k,
            pinch_point_k=orc.pinch_point_k,
            max_efficiency=orc.max_efficiency,
            min_brine_inlet_c=orc.min_brine_inlet_c,
            cooling_parasitic_th_fraction=orc.cooling_parasitic_th_fraction,
            spot_price_eur_per_mwh=elec_price,
            orc_vom_eur_per_mwh_e=orc.vom_eur_per_mwh_e,
        )
    else:
        orc_unit = _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)

    # Series CHP cascade unit performance (only when series mode & ORC enabled)
    if orc.enabled and orc.cogeneration_mode == "series":
        t_mid_floor = max(
            doublet.min_reinjection_temp_c, t_dh_supply_c + orc.pinch_point_k
        )
        ser_orc_unit = _compute_orc_unit_performance(
            t_brine_in_c=t_brine_in_c,
            t_brine_out_floor_c=t_mid_floor,
            t_ambient_c=t_ambient_c,
            alpha_th_mw_per_m3_h_k=alpha_th,
            carnot_fraction=orc.carnot_fraction,
            condenser_approach_k=orc.condenser_approach_k,
            pinch_point_k=orc.pinch_point_k,
            max_efficiency=orc.max_efficiency,
            min_brine_inlet_c=orc.min_brine_inlet_c,
            cooling_parasitic_th_fraction=orc.cooling_parasitic_th_fraction,
            spot_price_eur_per_mwh=elec_price,
            orc_vom_eur_per_mwh_e=orc.vom_eur_per_mwh_e,
        )
        if ser_orc_unit.net_elec_mw_per_m3_h > 0.0:
            ser_dh_unit = _compute_dh_unit_performance(
                t_brine_in_c=ser_orc_unit.brine_out_c,
                t_inj_min_c=doublet.min_reinjection_temp_c,
                t_dh_supply_c=t_dh_supply_c,
                t_dh_return_c=t_dh_return_c,
                alpha_th_mw_per_m3_h_k=alpha_th,
                pinch_point_k=orc.pinch_point_k,
                hx_effectiveness=dh.hx_effectiveness,
                hp_boost_enabled=dh.hp_boost_enabled,
                hp_carnot_fraction=dh.hp_carnot_fraction,
            )
        else:
            ser_dh_unit = _UnitDhPerformance(0.0, 0.0, t_brine_in_c, 0.0, False, 0.0)
    else:
        ser_orc_unit = _UnitOrcPerformance(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, t_brine_in_c)
        ser_dh_unit = _UnitDhPerformance(0.0, 0.0, t_brine_in_c, 0.0, False, 0.0)

    has_series = (
        orc.enabled
        and orc.cogeneration_mode == "series"
        and ser_orc_unit.net_elec_mw_per_m3_h > 0.0
        and ser_dh_unit.heat_mw_per_m3_h > 0.0
        and ser_dh_unit.heat_mw_per_m3_h <= dh_unit.heat_mw_per_m3_h + 1e-12
    )

    esp_grid_price = max(0.0, elec_price + econ.grid_import_fee_eur_per_mwh)
    hp_grid_price = max(0.0, elec_price + econ.grid_import_fee_eur_per_mwh)

    seg_base_is_orc: list[bool] = []
    seg_cost_idle: list[float] = []
    seg_cost_orc: list[float] = []
    seg_cost_ser: list[float] = []
    seg_cost_dh: list[float] = []
    base_cost_terms: list[float] = []
    tranches: list[_Tranche] = []

    for seg in segments:
        c_idle = 0.0

        # ORC-only cost per m3/h
        if orc_unit.net_elec_mw_per_m3_h > 0.0:
            elec_c_orc = _net_mode_electricity_cost_per_m3_h(
                orc_unit.net_elec_mw_per_m3_h,
                seg.esp_mw_per_m3_h,
                elec_price,
                econ.grid_import_fee_eur_per_mwh,
            )
            c_orc = math.fsum(
                (
                    doublet.brine_vom_eur_per_m3,
                    orc.vom_eur_per_mwh_e * orc_unit.gross_elec_mw_per_m3_h,
                    elec_c_orc,
                )
            )
        else:
            c_orc = math.inf

        # Direct DH cost per m3/h
        if dh_unit.heat_mw_per_m3_h > 0.0:
            c_dh = math.fsum(
                (
                    doublet.brine_vom_eur_per_m3,
                    esp_grid_price * seg.esp_mw_per_m3_h,
                    hp_grid_price * dh_unit.hp_elec_mw_per_m3_h,
                )
            )
        else:
            c_dh = math.inf

        # Series CHP cost per m3/h
        if has_series:
            elec_c_ser = _net_mode_electricity_cost_per_m3_h(
                ser_orc_unit.net_elec_mw_per_m3_h,
                seg.esp_mw_per_m3_h + ser_dh_unit.hp_elec_mw_per_m3_h,
                elec_price,
                econ.grid_import_fee_eur_per_mwh,
            )
            c_ser = math.fsum(
                (
                    doublet.brine_vom_eur_per_m3,
                    orc.vom_eur_per_mwh_e * ser_orc_unit.gross_elec_mw_per_m3_h,
                    elec_c_ser,
                )
            )
        else:
            c_ser = math.inf

        base_is_orc = c_orc < c_idle
        c_base = c_orc if base_is_orc else c_idle

        seg_base_is_orc.append(base_is_orc)
        seg_cost_idle.append(c_idle)
        seg_cost_orc.append(c_orc)
        seg_cost_ser.append(c_ser)
        seg_cost_dh.append(c_dh)
        base_cost_terms.append(c_base * seg.delta_q_m3_h * dt_hours)

        # Lower convex envelope of {(0, c_base), (h_ser, c_ser), (h_dh, c_dh)}
        if dh_unit.heat_mw_per_m3_h > 0.0:
            h_dh = dh_unit.heat_mw_per_m3_h
            if has_series and ser_dh_unit.heat_mw_per_m3_h < h_dh - 1e-12:
                h_ser = ser_dh_unit.heat_mw_per_m3_h
                slope_1 = (c_ser - c_base) / h_ser
                slope_2 = (c_dh - c_ser) / (h_dh - h_ser)
                if slope_1 < slope_2 - 1e-14:
                    tranches.append(
                        _Tranche(
                            kind="seg_base_to_ser",
                            segment_index=seg.index,
                            capacity_mwh_th=h_ser * seg.delta_q_m3_h * dt_hours,
                            marginal_cost_eur_per_mwh_th=slope_1,
                            heat_per_m3_h_mw=h_ser,
                        )
                    )
                    tranches.append(
                        _Tranche(
                            kind="seg_ser_to_dh",
                            segment_index=seg.index,
                            capacity_mwh_th=(h_dh - h_ser)
                            * seg.delta_q_m3_h
                            * dt_hours,
                            marginal_cost_eur_per_mwh_th=slope_2,
                            heat_per_m3_h_mw=h_dh - h_ser,
                        )
                    )
                else:
                    slope_direct = (c_dh - c_base) / h_dh
                    tranches.append(
                        _Tranche(
                            kind="seg_base_to_dh",
                            segment_index=seg.index,
                            capacity_mwh_th=h_dh * seg.delta_q_m3_h * dt_hours,
                            marginal_cost_eur_per_mwh_th=slope_direct,
                            heat_per_m3_h_mw=h_dh,
                        )
                    )
            elif (
                has_series
                and abs(ser_dh_unit.heat_mw_per_m3_h - h_dh) <= 1e-12
                and c_ser < c_dh
            ):
                slope_ser = (c_ser - c_base) / ser_dh_unit.heat_mw_per_m3_h
                tranches.append(
                    _Tranche(
                        kind="seg_base_to_ser",
                        segment_index=seg.index,
                        capacity_mwh_th=ser_dh_unit.heat_mw_per_m3_h
                        * seg.delta_q_m3_h
                        * dt_hours,
                        marginal_cost_eur_per_mwh_th=slope_ser,
                        heat_per_m3_h_mw=ser_dh_unit.heat_mw_per_m3_h,
                    )
                )
            else:
                slope_direct = (c_dh - c_base) / h_dh
                tranches.append(
                    _Tranche(
                        kind="seg_base_to_dh",
                        segment_index=seg.index,
                        capacity_mwh_th=h_dh * seg.delta_q_m3_h * dt_hours,
                        marginal_cost_eur_per_mwh_th=slope_direct,
                        heat_per_m3_h_mw=h_dh,
                    )
                )

    # Auxiliary electric heat pump tranche
    aux_hp_elec_cost = hp_grid_price / aux.aux_hp_cop
    aux_hp_total_cost = aux_hp_elec_cost + aux.aux_hp_vom_eur_per_mwh_th
    aux_hp_cap = aux.aux_hp_max_mw_th * dt_hours
    if aux_hp_cap > 0.0:
        tranches.append(
            _Tranche(
                kind="aux_hp",
                segment_index=-1,
                capacity_mwh_th=aux_hp_cap,
                marginal_cost_eur_per_mwh_th=aux_hp_total_cost,
                heat_per_m3_h_mw=0.0,
            )
        )

    # Auxiliary gas peak boiler tranche
    boiler_fuel_cost = gas_price / aux.boiler_efficiency
    boiler_carbon_cost = (
        econ.gas_emission_factor_tco2_per_mwh_th * econ.carbon_price_eur_per_tco2
    ) / aux.boiler_efficiency
    boiler_total_cost = math.fsum(
        (boiler_fuel_cost, boiler_carbon_cost, aux.boiler_vom_eur_per_mwh_th)
    )
    boiler_cap = aux.boiler_max_mw_th * dt_hours
    if boiler_cap > 0.0:
        tranches.append(
            _Tranche(
                kind="aux_boiler",
                segment_index=-1,
                capacity_mwh_th=boiler_cap,
                marginal_cost_eur_per_mwh_th=boiler_total_cost,
                heat_per_m3_h_mw=0.0,
            )
        )

    # Deterministic tie-breaking: (marginal_cost, segment_index, kind_rank)
    kind_rank: dict[TrancheKind, int] = {
        "seg_base_to_ser": 0,
        "seg_base_to_dh": 1,
        "seg_ser_to_dh": 2,
        "aux_hp": 3,
        "aux_boiler": 4,
    }
    tranches.sort(
        key=lambda tr: (
            tr.marginal_cost_eur_per_mwh_th,
            tr.segment_index,
            kind_rank[tr.kind],
        )
    )
    max_supply = math.fsum(tr.capacity_mwh_th for tr in tranches)

    return _StepSupplyModel(
        dt_hours=dt_hours,
        electricity_price_eur_per_mwh=elec_price,
        gas_price_eur_per_mwh=gas_price,
        esp_grid_price_eur_per_mwh=esp_grid_price,
        hp_grid_price_eur_per_mwh=hp_grid_price,
        dh_heat_mw_per_m3_h=dh_unit.heat_mw_per_m3_h,
        dh_hp_elec_mw_per_m3_h=dh_unit.hp_elec_mw_per_m3_h,
        dh_brine_out_c=dh_unit.brine_out_c,
        orc_gross_mw_per_m3_h=orc_unit.gross_elec_mw_per_m3_h,
        orc_cool_mw_per_m3_h=orc_unit.cooling_elec_mw_per_m3_h,
        orc_net_mw_per_m3_h=orc_unit.net_elec_mw_per_m3_h,
        orc_brine_out_c=orc_unit.brine_out_c,
        ser_heat_mw_per_m3_h=ser_dh_unit.heat_mw_per_m3_h if has_series else 0.0,
        ser_hp_elec_mw_per_m3_h=ser_dh_unit.hp_elec_mw_per_m3_h if has_series else 0.0,
        ser_dh_brine_out_c=ser_dh_unit.brine_out_c if has_series else t_brine_in_c,
        ser_orc_gross_mw_per_m3_h=ser_orc_unit.gross_elec_mw_per_m3_h
        if has_series
        else 0.0,
        ser_orc_cool_mw_per_m3_h=ser_orc_unit.cooling_elec_mw_per_m3_h
        if has_series
        else 0.0,
        ser_orc_net_mw_per_m3_h=ser_orc_unit.net_elec_mw_per_m3_h
        if has_series
        else 0.0,
        segments=segments,
        seg_base_is_orc=tuple(seg_base_is_orc),
        seg_cost_idle_eur_per_m3_h=tuple(seg_cost_idle),
        seg_cost_orc_eur_per_m3_h=tuple(seg_cost_orc),
        seg_cost_ser_eur_per_m3_h=tuple(seg_cost_ser),
        seg_cost_dh_eur_per_m3_h=tuple(seg_cost_dh),
        base_cost_eur=math.fsum(base_cost_terms),
        tranches=tuple(tranches),
        max_supply_mwh_th=max_supply,
        aux_boiler_fuel_cost_per_mwh_th=boiler_fuel_cost,
        aux_boiler_carbon_cost_per_mwh_th=boiler_carbon_cost,
        aux_boiler_vom_per_mwh_th=aux.boiler_vom_eur_per_mwh_th,
        aux_boiler_total_cost_per_mwh_th=boiler_total_cost,
        aux_boiler_cap_mwh_th=boiler_cap,
        aux_hp_elec_cost_per_mwh_th=aux_hp_elec_cost,
        aux_hp_vom_per_mwh_th=aux.aux_hp_vom_eur_per_mwh_th,
        aux_hp_total_cost_per_mwh_th=aux_hp_total_cost,
        aux_hp_cap_mwh_th=aux_hp_cap,
        aux_hp_cop=aux.aux_hp_cop,
        brine_vom_eur_per_m3=doublet.brine_vom_eur_per_m3,
        orc_vom_eur_per_mwh_e=orc.vom_eur_per_mwh_e,
        grid_import_fee_eur_per_mwh=econ.grid_import_fee_eur_per_mwh,
        min_reinjection_temp_c=doublet.min_reinjection_temp_c,
    )


def _assemble_step_dispatch(
    model: _StepSupplyModel,
    seg_q_orc: list[float],
    seg_q_ser: list[float],
    seg_q_dh: list[float],
    aux_hp_mwh: float,
    aux_boiler_mwh: float,
    tes_charge_mwh: float,
    tes_discharge_mwh: float,
    tes_throughput_cost_eur_per_mwh: float,
) -> _StepDispatch:
    """Compute physical totals and exact itemized economics from segment flows."""
    dt = model.dt_hours
    q_orc_total = math.fsum(seg_q_orc)
    q_ser_total = math.fsum(seg_q_ser)
    q_dh_total = math.fsum(seg_q_dh)
    q_total = math.fsum((q_orc_total, q_ser_total, q_dh_total))

    geo_direct_mwh = q_dh_total * model.dh_heat_mw_per_m3_h * dt
    geo_series_mwh = q_ser_total * model.ser_heat_mw_per_m3_h * dt

    orc_gross_mwh = math.fsum(
        (
            q_orc_total * model.orc_gross_mw_per_m3_h * dt,
            q_ser_total * model.ser_orc_gross_mw_per_m3_h * dt,
        )
    )
    orc_cool_mwh = math.fsum(
        (
            q_orc_total * model.orc_cool_mw_per_m3_h * dt,
            q_ser_total * model.ser_orc_cool_mw_per_m3_h * dt,
        )
    )
    hp_boost_mwh = math.fsum(
        (
            q_dh_total * model.dh_hp_elec_mw_per_m3_h * dt,
            q_ser_total * model.ser_hp_elec_mw_per_m3_h * dt,
        )
    )
    aux_hp_elec_mwh = aux_hp_mwh / model.aux_hp_cop if aux_hp_mwh > 0.0 else 0.0

    esp_terms: list[float] = []
    net_elec_cost_terms: list[float] = []
    orc_rev_terms: list[float] = []
    esp_hp_cost_terms: list[float] = []

    spot = model.electricity_price_eur_per_mwh
    fee = model.grid_import_fee_eur_per_mwh

    for seg in model.segments:
        idx = seg.index
        qo = seg_q_orc[idx]
        qs = seg_q_ser[idx]
        qd = seg_q_dh[idx]
        esp_terms.append((qo + qs + qd) * seg.esp_mw_per_m3_h * dt)

        if qo > 0.0:
            c_e_orc = (
                _net_mode_electricity_cost_per_m3_h(
                    model.orc_net_mw_per_m3_h,
                    seg.esp_mw_per_m3_h,
                    spot,
                    fee,
                )
                * qo
                * dt
            )
            net_elec_cost_terms.append(c_e_orc)
            if c_e_orc < 0.0:
                orc_rev_terms.append(-c_e_orc)
            else:
                esp_hp_cost_terms.append(c_e_orc)

        if qs > 0.0:
            c_e_ser = (
                _net_mode_electricity_cost_per_m3_h(
                    model.ser_orc_net_mw_per_m3_h,
                    seg.esp_mw_per_m3_h + model.ser_hp_elec_mw_per_m3_h,
                    spot,
                    fee,
                )
                * qs
                * dt
            )
            net_elec_cost_terms.append(c_e_ser)
            if c_e_ser < 0.0:
                orc_rev_terms.append(-c_e_ser)
            else:
                esp_hp_cost_terms.append(c_e_ser)

        if qd > 0.0:
            c_e_dh = (
                math.fsum(
                    (
                        model.esp_grid_price_eur_per_mwh * seg.esp_mw_per_m3_h,
                        model.hp_grid_price_eur_per_mwh * model.dh_hp_elec_mw_per_m3_h,
                    )
                )
                * qd
                * dt
            )
            net_elec_cost_terms.append(c_e_dh)
            esp_hp_cost_terms.append(c_e_dh)

    esp_mwh = math.fsum(esp_terms)
    net_elec_mwh = math.fsum(
        (orc_gross_mwh, -orc_cool_mwh, -esp_mwh, -hp_boost_mwh, -aux_hp_elec_mwh)
    )

    if q_total > 0.0:
        t_inj = (
            math.fsum(
                (
                    q_orc_total * model.orc_brine_out_c,
                    q_ser_total * model.ser_dh_brine_out_c,
                    q_dh_total * model.dh_brine_out_c,
                )
            )
            / q_total
        )
    else:
        t_inj = model.min_reinjection_temp_c

    net_elec_cost_eur = math.fsum(net_elec_cost_terms)
    orc_gross_export_rev_eur = math.fsum(orc_rev_terms)
    esp_and_hp_cost_eur = math.fsum(esp_hp_cost_terms)
    aux_hp_elec_cost_eur = aux_hp_mwh * model.aux_hp_elec_cost_per_mwh_th
    aux_hp_vom_cost_eur = aux_hp_mwh * model.aux_hp_vom_per_mwh_th
    aux_boiler_fuel_cost_eur = aux_boiler_mwh * model.aux_boiler_fuel_cost_per_mwh_th
    aux_boiler_carbon_cost_eur = (
        aux_boiler_mwh * model.aux_boiler_carbon_cost_per_mwh_th
    )
    aux_boiler_vom_cost_eur = aux_boiler_mwh * model.aux_boiler_vom_per_mwh_th
    brine_vom_cost_eur = q_total * dt * model.brine_vom_eur_per_m3
    orc_vom_cost_eur = orc_gross_mwh * model.orc_vom_eur_per_mwh_e
    tes_cost_eur = (
        tes_charge_mwh + tes_discharge_mwh
    ) * tes_throughput_cost_eur_per_mwh

    step_cost_eur = math.fsum(
        (
            net_elec_cost_eur,
            aux_hp_elec_cost_eur,
            aux_hp_vom_cost_eur,
            aux_boiler_fuel_cost_eur,
            aux_boiler_carbon_cost_eur,
            aux_boiler_vom_cost_eur,
            brine_vom_cost_eur,
            orc_vom_cost_eur,
            tes_cost_eur,
        )
    )

    return _StepDispatch(
        dt_hours=dt,
        tes_charge_mwh_th=tes_charge_mwh,
        tes_discharge_mwh_th=tes_discharge_mwh,
        brine_flow_dh_m3_h=q_dh_total,
        brine_flow_orc_m3_h=q_orc_total,
        brine_flow_series_m3_h=q_ser_total,
        brine_flow_total_m3_h=q_total,
        geothermal_direct_heat_mwh_th=geo_direct_mwh,
        geothermal_series_heat_mwh_th=geo_series_mwh,
        aux_boiler_heat_mwh_th=aux_boiler_mwh,
        aux_hp_heat_mwh_th=aux_hp_mwh,
        orc_gross_mwh_e=orc_gross_mwh,
        orc_cooling_mwh_e=orc_cool_mwh,
        esp_mwh_e=esp_mwh,
        hp_boost_mwh_e=hp_boost_mwh,
        aux_hp_mwh_e=aux_hp_elec_mwh,
        net_electricity_mwh_e=net_elec_mwh,
        reinjection_temp_c=t_inj,
        net_electricity_cost_eur=net_elec_cost_eur,
        orc_gross_export_revenue_eur=orc_gross_export_rev_eur,
        esp_and_hp_electricity_cost_eur=esp_and_hp_cost_eur,
        aux_hp_electricity_cost_eur=aux_hp_elec_cost_eur,
        aux_hp_vom_cost_eur=aux_hp_vom_cost_eur,
        aux_boiler_fuel_cost_eur=aux_boiler_fuel_cost_eur,
        aux_boiler_carbon_cost_eur=aux_boiler_carbon_cost_eur,
        aux_boiler_vom_cost_eur=aux_boiler_vom_cost_eur,
        brine_vom_cost_eur=brine_vom_cost_eur,
        orc_vom_cost_eur=orc_vom_cost_eur,
        tes_throughput_cost_eur=tes_cost_eur,
        step_cost_eur=step_cost_eur,
    )


def _reconstruct_optimal_step(
    model: _StepSupplyModel,
    heat_supply_mwh_th: float,
    tes_charge_mwh: float,
    tes_discharge_mwh: float,
    tes_throughput_cost_eur_per_mwh: float,
) -> _StepDispatch:
    """Recover exact optimal segment flows and aux outputs for given supply H_t."""
    n_seg = len(model.segments)
    seg_q_orc = [
        model.segments[i].delta_q_m3_h if model.seg_base_is_orc[i] else 0.0
        for i in range(n_seg)
    ]
    seg_q_ser = [0.0] * n_seg
    seg_q_dh = [0.0] * n_seg
    aux_hp_mwh = 0.0
    aux_boiler_mwh = 0.0

    rem = max(0.0, heat_supply_mwh_th)
    dt = model.dt_hours

    for tr in model.tranches:
        if rem <= 0.0:
            break
        take = rem if rem < tr.capacity_mwh_th else tr.capacity_mwh_th
        rem -= take
        if tr.kind == "aux_hp":
            aux_hp_mwh += take
        elif tr.kind == "aux_boiler":
            aux_boiler_mwh += take
        else:
            idx = tr.segment_index
            dq_shift = take / (tr.heat_per_m3_h_mw * dt)
            if tr.kind == "seg_base_to_dh":
                if model.seg_base_is_orc[idx]:
                    seg_q_orc[idx] = max(0.0, seg_q_orc[idx] - dq_shift)
                seg_q_dh[idx] += dq_shift
            elif tr.kind == "seg_base_to_ser":
                if model.seg_base_is_orc[idx]:
                    seg_q_orc[idx] = max(0.0, seg_q_orc[idx] - dq_shift)
                seg_q_ser[idx] += dq_shift
            else:  # seg_ser_to_dh
                seg_q_ser[idx] = max(0.0, seg_q_ser[idx] - dq_shift)
                seg_q_dh[idx] += dq_shift

    return _assemble_step_dispatch(
        model=model,
        seg_q_orc=seg_q_orc,
        seg_q_ser=seg_q_ser,
        seg_q_dh=seg_q_dh,
        aux_hp_mwh=aux_hp_mwh,
        aux_boiler_mwh=aux_boiler_mwh,
        tes_charge_mwh=tes_charge_mwh,
        tes_discharge_mwh=tes_discharge_mwh,
        tes_throughput_cost_eur_per_mwh=tes_throughput_cost_eur_per_mwh,
    )


# ---------------------------------------------------------------------------
# 6. Exact Step Cost Phi_t(Delta S) & Backward Terminal Feasibility Envelope
# ---------------------------------------------------------------------------
def _build_step_phi_segments(
    model: _StepSupplyModel,
    demand_mwh_th: float,
    tes: _TesConfig,
) -> tuple[float, float, tuple[tuple[float, float], ...]]:
    """Build exact convex piecewise-linear step cost Phi_t(Delta S) on [L_t, U_t].

    Returns ``(delta_s_min, delta_s_max, segments)`` where each segment is
    ``(width_mwh_soc, slope_eur_per_mwh_soc)`` ordered by non-decreasing slope.
    """
    dt = model.dt_hours
    eta_c = tes.charge_efficiency
    eta_d = tes.discharge_efficiency
    kappa = tes.throughput_cost_eur_per_mwh_th
    c_max = tes.max_charge_mw_th * dt
    d_max = tes.max_discharge_mw_th * dt
    h_max = model.max_supply_mwh_th

    # Discharge region bounds: E_d in [max(0, demand - h_max), min(d_max, demand)]
    min_discharge = max(0.0, demand_mwh_th - h_max)
    max_discharge = min(d_max, demand_mwh_th)
    if min_discharge > max_discharge + _FEASIBILITY_TOL:
        raise ValueError(
            f"Infeasible demand {demand_mwh_th:.4f} MWh_th exceeds max supply "
            f"({h_max:.4f}) + max TES discharge ({d_max:.4f})"
        )

    delta_s_min = -max_discharge / eta_d
    if demand_mwh_th > h_max:
        delta_s_max = -min_discharge / eta_d
    else:
        max_charge = min(c_max, h_max - demand_mwh_th)
        delta_s_max = eta_c * max_charge

    if delta_s_max < delta_s_min - _FEASIBILITY_TOL:
        raise ValueError("Infeasible TES transition bounds for timestep")
    if delta_s_max < delta_s_min:
        delta_s_max = delta_s_min

    # Supply heat range spanned as Delta S moves from delta_s_min to delta_s_max
    h_lo = max(0.0, demand_mwh_th + eta_d * delta_s_min)
    h_mid = min(demand_mwh_th, h_max)
    h_hi = demand_mwh_th + (
        delta_s_max / eta_c if delta_s_max > 0.0 else eta_d * delta_s_max
    )

    segments: list[tuple[float, float]] = []
    pos = 0.0
    for tr in model.tranches:
        tr_lo = pos
        tr_hi = pos + tr.capacity_mwh_th
        pos = tr_hi
        if tr_hi <= h_lo:
            continue
        if tr_lo >= h_hi:
            break

        # Overlap with discharge side [h_lo, h_mid]
        if h_mid > h_lo:
            ov_lo = max(tr_lo, h_lo)
            ov_hi = min(tr_hi, h_mid)
            if ov_hi > ov_lo:
                w_soc = (ov_hi - ov_lo) / eta_d
                slope = eta_d * (tr.marginal_cost_eur_per_mwh_th - kappa)
                segments.append((w_soc, slope))

        # Overlap with charge side [h_mid, h_hi] (only exists when delta_s_max > 0)
        if delta_s_max > 0.0 and h_hi > h_mid:
            ov_lo = max(tr_lo, h_mid)
            ov_hi = min(tr_hi, h_hi)
            if ov_hi > ov_lo:
                w_soc = eta_c * (ov_hi - ov_lo)
                slope = (tr.marginal_cost_eur_per_mwh_th + kappa) / eta_c
                segments.append((w_soc, slope))

    return delta_s_min, delta_s_max, tuple(segments)


def _compute_backward_feasibility_envelope(
    delta_s_bounds: Sequence[tuple[float, float]],
    gammas: Sequence[float],
    tes: _TesConfig,
) -> tuple[list[float], list[float]]:
    """Compute exact backward terminal TES feasibility envelope [env_min, env_max]."""
    horizon = len(delta_s_bounds)
    env_min = [0.0] * (horizon + 1)
    env_max = [0.0] * (horizon + 1)
    env_min[horizon] = tes.terminal_min_soc_mwh_th
    env_max[horizon] = tes.terminal_max_soc_mwh_th

    for t in range(horizon - 1, -1, -1):
        lo_ds, hi_ds = delta_s_bounds[t]
        gamma = gammas[t]
        next_min = env_min[t + 1]
        next_max = env_max[t + 1]

        if gamma == 0.0:
            tol = max(
                _FEASIBILITY_TOL,
                1e-12 * max(1.0, abs(next_min), abs(next_max), tes.capacity_mwh_th),
            )
            if hi_ds < next_min - tol or lo_ds > next_max + tol:
                raise ValueError(
                    f"Infeasible TES terminal envelope at gamma==0 step {t}: "
                    f"[{lo_ds:.6f}, {hi_ds:.6f}] does not intersect "
                    f"[{next_min:.6f}, {next_max:.6f}]"
                )
            env_min[t] = tes.min_soc_mwh_th
            env_max[t] = tes.capacity_mwh_th
        else:
            # Check feasibility in step-(t+1) physical MWh before dividing by gamma
            # to avoid 1-ULP blowup when gamma is tiny.
            tol = max(
                _FEASIBILITY_TOL,
                1e-12 * max(1.0, abs(next_min), abs(next_max), tes.capacity_mwh_th),
            )
            max_reach = gamma * tes.capacity_mwh_th + hi_ds
            min_reach = gamma * tes.min_soc_mwh_th + lo_ds
            if max_reach < next_min - tol or min_reach > next_max + tol:
                raise ValueError(
                    f"Infeasible TES terminal envelope at step {t}: "
                    f"reachable [{min_reach:.6f}, {max_reach:.6f}] does not intersect "
                    f"[{next_min:.6f}, {next_max:.6f}]"
                )

            need_lo = next_min - hi_ds
            if need_lo <= gamma * tes.min_soc_mwh_th:
                req_min = tes.min_soc_mwh_th
            elif need_lo >= gamma * tes.capacity_mwh_th:
                req_min = tes.capacity_mwh_th
            else:
                req_min = _clamp(
                    need_lo / gamma, tes.min_soc_mwh_th, tes.capacity_mwh_th
                )

            need_hi = next_max - lo_ds
            if need_hi >= gamma * tes.capacity_mwh_th:
                req_max = tes.capacity_mwh_th
            elif need_hi <= gamma * tes.min_soc_mwh_th:
                req_max = tes.min_soc_mwh_th
            else:
                req_max = _clamp(
                    need_hi / gamma, tes.min_soc_mwh_th, tes.capacity_mwh_th
                )

            if req_min > req_max:
                mid = 0.5 * (req_min + req_max)
                req_min = mid
                req_max = mid
            env_min[t] = req_min
            env_max[t] = req_max

    init_tol = max(
        _FEASIBILITY_TOL,
        1e-12 * max(1.0, abs(env_min[0]), abs(env_max[0]), tes.capacity_mwh_th),
    )
    if (
        tes.initial_soc_mwh_th < env_min[0] - init_tol
        or tes.initial_soc_mwh_th > env_max[0] + init_tol
    ):
        raise ValueError(
            f"Initial TES SoC ({tes.initial_soc_mwh_th:.6f} MWh) lies outside "
            f"terminal feasibility envelope [{env_min[0]:.6f}, {env_max[0]:.6f}]"
        )
    return env_min, env_max


# ---------------------------------------------------------------------------
# 7. Exact O(T log T) Two-Heap Slope Trick Bellman DP
# ---------------------------------------------------------------------------
def _solve_slope_trick_dp(
    phi_steps: Sequence[tuple[float, float, tuple[tuple[float, float], ...]]],
    gammas: Sequence[float],
    tes: _TesConfig,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Solve exact convex piecewise-linear TES dispatch in O(T log T) via two heaps.

    Uses a dual min-heap / max-heap representation of the subdifferential of the
    forward Bellman value function with scale renormalization (preventing IEEE-754
    underflow over 35,040+ steps) and exact ``gamma == 0`` state-decoupling resets.

    Returns:
        ``(soc_trajectory, delta_s_list, charge_mwh_list, discharge_mwh_list)``.
    """
    horizon = len(phi_steps)
    s_min = tes.min_soc_mwh_th
    s_max = tes.capacity_mwh_th

    # Per-piece storage indexed by pid
    piece_step: list[int] = []
    rem_hat: list[float] = []
    stored_slope: list[float] = []
    hat_to_phys: list[float] = []
    used_phys: list[float] = []

    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []

    a_hat = tes.initial_soc_mwh_th
    b_hat = tes.initial_soc_mwh_th
    scale_g = 1.0

    def _renormalize(factor: float) -> None:
        nonlocal a_hat, b_hat
        a_hat *= factor
        b_hat *= factor
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        seen: set[int] = set()
        for _, pid in min_heap:
            if pid in seen:
                continue
            seen.add(pid)
            w = rem_hat[pid]
            if w <= 0.0:
                continue
            new_w = w * factor
            cur_h2p = hat_to_phys[pid]
            cur_slope = stored_slope[pid]
            decoupled = (
                factor <= 0.0
                or new_w <= _DEAD_WIDTH_THRESHOLD
                or cur_h2p > _MAX_RESCALE_MAGNITUDE * factor
                or abs(cur_slope) > _MAX_RESCALE_MAGNITUDE * factor
            )
            if not decoupled:
                next_h2p = cur_h2p / factor
                next_slope = cur_slope / factor
                if not (math.isfinite(next_h2p) and math.isfinite(next_slope)):
                    decoupled = True
            if decoupled:
                if cur_slope < 0.0:
                    used_phys[pid] += w * cur_h2p
                    a_hat = min(b_hat, a_hat + new_w)
                else:
                    b_hat = max(a_hat, b_hat - new_w)
                rem_hat[pid] = 0.0
                continue
            rem_hat[pid] = new_w
            hat_to_phys[pid] = next_h2p
            stored_slope[pid] = next_slope
            new_min.append((next_slope, pid))
            new_max.append((-next_slope, -pid))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap[:] = new_min
        max_heap[:] = new_max

    def _trim_left(need_hat: float) -> None:
        rem = need_hat
        while rem > 0.0 and min_heap:
            slope_key, pid = heapq.heappop(min_heap)
            avail = rem_hat[pid]
            if avail <= 0.0:
                continue
            if avail <= rem:
                rem_hat[pid] = 0.0
                used_phys[pid] += avail * hat_to_phys[pid]
                rem -= avail
            else:
                rem_hat[pid] = avail - rem
                used_phys[pid] += rem * hat_to_phys[pid]
                heapq.heappush(min_heap, (slope_key, pid))
                rem = 0.0

    def _trim_right(need_hat: float) -> None:
        rem = need_hat
        while rem > 0.0 and max_heap:
            neg_slope_key, neg_pid = heapq.heappop(max_heap)
            pid = -neg_pid
            avail = rem_hat[pid]
            if avail <= 0.0:
                continue
            if avail <= rem:
                rem_hat[pid] = 0.0
                rem -= avail
            else:
                rem_hat[pid] = avail - rem
                heapq.heappush(max_heap, (neg_slope_key, neg_pid))
                rem = 0.0

    def _finalize_current_window(
        target_min_phys: float, target_max_phys: float
    ) -> None:
        nonlocal a_hat, b_hat
        t_min_hat = target_min_phys / scale_g
        t_max_hat = target_max_phys / scale_g
        if a_hat < t_min_hat:
            _trim_left(t_min_hat - a_hat)
            a_hat = t_min_hat
        if b_hat > t_max_hat:
            _trim_right(b_hat - t_max_hat)
            b_hat = t_max_hat
        # Commit all remaining pieces with strictly negative slope
        while min_heap:
            slope_key, pid = heapq.heappop(min_heap)
            avail = rem_hat[pid]
            if avail <= 0.0:
                continue
            if slope_key < 0.0:
                used_phys[pid] += avail * hat_to_phys[pid]
                rem_hat[pid] = 0.0
            else:
                # All remaining pieces have slope >= 0: discard
                break
        # Mark any untouched live pieces dead
        for _, neg_pid in max_heap:
            pid = -neg_pid
            if rem_hat[pid] > 0.0:
                rem_hat[pid] = 0.0
        min_heap.clear()
        max_heap.clear()

    for t in range(horizon):
        lo_ds, hi_ds, segs = phi_steps[t]
        gamma = gammas[t]

        if gamma == 0.0:
            # S_{t+1} = Delta S_t is decoupled from S_t: finalize prefix [0..t-1]
            _finalize_current_window(s_min, s_max)
            a_hat = 0.0
            b_hat = 0.0
            scale_g = 1.0
        else:
            if scale_g < 1.0 and scale_g * gamma < _RENORM_SCALE_THRESHOLD:
                _renormalize(scale_g)
                scale_g = 1.0
            scale_g *= gamma
            if scale_g < _RENORM_SCALE_THRESHOLD:
                _renormalize(scale_g)
                scale_g = 1.0

        inv_g = 1.0 / scale_g
        a_hat += lo_ds * inv_g
        b_hat += hi_ds * inv_g

        for w_phys, slope_phys in segs:
            if w_phys <= 0.0:
                continue
            pid = len(piece_step)
            w_hat = w_phys * inv_g
            s_stored = slope_phys * scale_g
            piece_step.append(t)
            rem_hat.append(w_hat)
            stored_slope.append(s_stored)
            hat_to_phys.append(scale_g)
            used_phys.append(0.0)
            heapq.heappush(min_heap, (s_stored, pid))
            heapq.heappush(max_heap, (-s_stored, -pid))

        s_min_hat = s_min * inv_g
        s_max_hat = s_max * inv_g
        if a_hat < s_min_hat:
            _trim_left(s_min_hat - a_hat)
            a_hat = s_min_hat
        if b_hat > s_max_hat:
            _trim_right(b_hat - s_max_hat)
            b_hat = s_max_hat

    # Finalize terminal window [S_{T,min}, S_{T,max}]
    _finalize_current_window(tes.terminal_min_soc_mwh_th, tes.terminal_max_soc_mwh_th)

    # Accumulate committed widths per step using math.fsum
    per_step_used: list[list[float]] = [[] for _ in range(horizon)]
    for pid, step_idx in enumerate(piece_step):
        u_val = used_phys[pid]
        if u_val > 0.0:
            per_step_used[step_idx].append(u_val)

    soc: list[float] = [tes.initial_soc_mwh_th]
    delta_s_list: list[float] = []
    charge_list: list[float] = []
    discharge_list: list[float] = []

    for t in range(horizon):
        lo_ds, hi_ds, _ = phi_steps[t]
        ds = _clamp(lo_ds + math.fsum(per_step_used[t]), lo_ds, hi_ds)
        s_next = gammas[t] * soc[t] + ds
        # Clamp sub-1e-12 relative floating dust to box bounds
        lo_box = tes.terminal_min_soc_mwh_th if t == horizon - 1 else s_min
        hi_box = tes.terminal_max_soc_mwh_th if t == horizon - 1 else s_max
        box_tol = max(1e-7, 1e-12 * max(1.0, abs(lo_box), abs(hi_box)))
        if s_next < lo_box and s_next >= lo_box - box_tol:
            ds += lo_box - s_next
            s_next = lo_box
        elif s_next > hi_box and s_next <= hi_box + box_tol:
            ds -= s_next - hi_box
            s_next = hi_box

        delta_s_list.append(ds)
        soc.append(s_next)
        if ds >= 0.0:
            charge_list.append(ds / tes.charge_efficiency)
            discharge_list.append(0.0)
        else:
            charge_list.append(0.0)
            discharge_list.append(-ds * tes.discharge_efficiency)

    return soc, delta_s_list, charge_list, discharge_list


# ---------------------------------------------------------------------------
# 8. Heat-Only Baseline Dispatch (Enforcing Exact Backward Feasibility Envelope)
# ---------------------------------------------------------------------------
def _run_baseline_dispatch(
    models: Sequence[_StepSupplyModel],
    demand_mwh_list: Sequence[float],
    delta_s_bounds: Sequence[tuple[float, float]],
    gammas: Sequence[float],
    tes: _TesConfig,
    env_min: Sequence[float],
    env_max: Sequence[float],
) -> tuple[list[_StepDispatch], list[float]]:
    """Run heat-only (no ORC, no arbitrage) baseline inside exact feasibility envelope.

    Because every decision lies inside the exact feasible set of the optimizer
    (including terminal TES SoC bounds), ``optimized_cost <= baseline_cost`` holds
    unconditionally.
    """
    horizon = len(models)
    soc: list[float] = [tes.initial_soc_mwh_th]
    dispatches: list[_StepDispatch] = []

    for t in range(horizon):
        model = models[t]
        demand = demand_mwh_list[t]
        lo_ds, hi_ds = delta_s_bounds[t]
        gamma = gammas[t]

        # Enforce exact backward terminal TES feasibility envelope
        env_lo_ds = max(lo_ds, env_min[t + 1] - gamma * soc[t])
        env_hi_ds = min(hi_ds, env_max[t + 1] - gamma * soc[t])
        if env_lo_ds > env_hi_ds:
            ds = 0.5 * (env_lo_ds + env_hi_ds)
        else:
            # Rule-based baseline: hold Delta S == 0 unless envelope forces movement
            ds = _clamp(0.0, env_lo_ds, env_hi_ds)

        s_next = _clamp(gamma * soc[t] + ds, env_min[t + 1], env_max[t + 1])
        soc.append(s_next)

        if ds >= 0.0:
            charge_mwh = ds / tes.charge_efficiency
            discharge_mwh = 0.0
        else:
            charge_mwh = 0.0
            discharge_mwh = -ds * tes.discharge_efficiency

        heat_needed = max(0.0, demand + charge_mwh - discharge_mwh)

        # Heat-only supply merit: direct geothermal DH (no ORC) -> aux HP -> aux boiler
        n_seg = len(model.segments)
        seg_q_orc = [0.0] * n_seg
        seg_q_ser = [0.0] * n_seg
        seg_q_dh = [0.0] * n_seg
        rem = heat_needed
        dt = model.dt_hours

        if model.dh_heat_mw_per_m3_h > 0.0 and rem > 0.0:
            for seg in model.segments:
                if rem <= 0.0:
                    break
                seg_cap_mwh = seg.delta_q_m3_h * model.dh_heat_mw_per_m3_h * dt
                take = rem if rem < seg_cap_mwh else seg_cap_mwh
                seg_q_dh[seg.index] = take / (model.dh_heat_mw_per_m3_h * dt)
                rem -= take

        aux_hp_mwh = 0.0
        if rem > 0.0 and model.aux_hp_cap_mwh_th > 0.0:
            take = rem if rem < model.aux_hp_cap_mwh_th else model.aux_hp_cap_mwh_th
            aux_hp_mwh = take
            rem -= take

        aux_boiler_mwh = 0.0
        if rem > 0.0 and model.aux_boiler_cap_mwh_th > 0.0:
            take = (
                rem
                if rem < model.aux_boiler_cap_mwh_th
                else model.aux_boiler_cap_mwh_th
            )
            aux_boiler_mwh = take
            rem -= take

        dispatches.append(
            _assemble_step_dispatch(
                model=model,
                seg_q_orc=seg_q_orc,
                seg_q_ser=seg_q_ser,
                seg_q_dh=seg_q_dh,
                aux_hp_mwh=aux_hp_mwh,
                aux_boiler_mwh=aux_boiler_mwh,
                tes_charge_mwh=charge_mwh,
                tes_discharge_mwh=discharge_mwh,
                tes_throughput_cost_eur_per_mwh=tes.throughput_cost_eur_per_mwh_th,
            )
        )

    return dispatches, soc


# ---------------------------------------------------------------------------
# 9. Aggregation, LCOH, Emissions & Public Dispatch Entrypoint
# ---------------------------------------------------------------------------
def _compute_lcoh(
    net_dispatch_cost_eur: float,
    total_hours: float,
    delivered_heat_mwh_th: float,
    econ: _EconomicsConfig,
) -> float | None:
    """Compute annualized Levelized Cost of Heat (LCOH) in EUR/MWh_th."""
    if delivered_heat_mwh_th <= 0.0:
        return None
    annual_scale = _HOURS_PER_YEAR / total_hours
    annual_heat_mwh = delivered_heat_mwh_th * annual_scale
    r = econ.discount_rate
    n = econ.project_lifetime_years
    if r > 0.0:
        growth = (1.0 + r) ** n
        crf = (r * growth) / (growth - 1.0)
    else:
        crf = 1.0 / float(n)
    annualized_capex = econ.capex_eur * crf
    annualized_net_opex = (
        econ.fixed_om_eur_per_year + net_dispatch_cost_eur * annual_scale
    )
    return (annualized_capex + annualized_net_opex) / annual_heat_mwh


def _aggregate_run(
    dispatches: Sequence[_StepDispatch],
    demand_mwh_list: Sequence[float],
    gammas: Sequence[float],
    soc: Sequence[float],
    aux: _AuxiliaryConfig,
    econ: _EconomicsConfig,
) -> dict[str, object]:
    """Aggregate dispatch steps into exact economics, energy, and emissions dicts."""
    total_cost_eur = math.fsum(d.step_cost_eur for d in dispatches)

    net_elec_cost_eur = math.fsum(d.net_electricity_cost_eur for d in dispatches)
    orc_export_rev_eur = math.fsum(d.orc_gross_export_revenue_eur for d in dispatches)
    esp_and_hp_cost_eur = math.fsum(
        d.esp_and_hp_electricity_cost_eur for d in dispatches
    )
    aux_hp_elec_cost_eur = math.fsum(d.aux_hp_electricity_cost_eur for d in dispatches)
    aux_hp_vom_cost_eur = math.fsum(d.aux_hp_vom_cost_eur for d in dispatches)
    aux_boiler_fuel_cost_eur = math.fsum(d.aux_boiler_fuel_cost_eur for d in dispatches)
    aux_boiler_carbon_cost_eur = math.fsum(
        d.aux_boiler_carbon_cost_eur for d in dispatches
    )
    aux_boiler_vom_cost_eur = math.fsum(d.aux_boiler_vom_cost_eur for d in dispatches)
    brine_vom_cost_eur = math.fsum(d.brine_vom_cost_eur for d in dispatches)
    orc_vom_cost_eur = math.fsum(d.orc_vom_cost_eur for d in dispatches)
    tes_cost_eur = math.fsum(d.tes_throughput_cost_eur for d in dispatches)

    reconciled_cost_eur = math.fsum(
        (
            esp_and_hp_cost_eur,
            -orc_export_rev_eur,
            aux_hp_elec_cost_eur,
            aux_hp_vom_cost_eur,
            aux_boiler_fuel_cost_eur,
            aux_boiler_carbon_cost_eur,
            aux_boiler_vom_cost_eur,
            brine_vom_cost_eur,
            orc_vom_cost_eur,
            tes_cost_eur,
        )
    )
    parity_error_eur = abs(reconciled_cost_eur - total_cost_eur)

    demand_total_mwh = math.fsum(demand_mwh_list)
    geo_direct_mwh = math.fsum(d.geothermal_direct_heat_mwh_th for d in dispatches)
    geo_series_mwh = math.fsum(d.geothermal_series_heat_mwh_th for d in dispatches)
    geo_total_mwh = geo_direct_mwh + geo_series_mwh
    aux_boiler_mwh = math.fsum(d.aux_boiler_heat_mwh_th for d in dispatches)
    aux_hp_mwh = math.fsum(d.aux_hp_heat_mwh_th for d in dispatches)
    tes_charge_mwh = math.fsum(d.tes_charge_mwh_th for d in dispatches)
    tes_discharge_mwh = math.fsum(d.tes_discharge_mwh_th for d in dispatches)
    tes_standby_loss_mwh = math.fsum(
        (1.0 - gammas[t]) * soc[t] for t in range(len(dispatches))
    )

    orc_gross_mwh = math.fsum(d.orc_gross_mwh_e for d in dispatches)
    orc_cool_mwh = math.fsum(d.orc_cooling_mwh_e for d in dispatches)
    esp_mwh = math.fsum(d.esp_mwh_e for d in dispatches)
    hp_boost_mwh = math.fsum(d.hp_boost_mwh_e for d in dispatches)
    aux_hp_elec_mwh = math.fsum(d.aux_hp_mwh_e for d in dispatches)
    orc_net_plant_mwh = math.fsum((orc_gross_mwh, -orc_cool_mwh, -esp_mwh))
    net_site_elec_mwh = math.fsum(d.net_electricity_mwh_e for d in dispatches)
    total_brine_m3 = math.fsum(d.brine_flow_total_m3_h * d.dt_hours for d in dispatches)

    aux_boiler_co2 = (
        aux_boiler_mwh / aux.boiler_efficiency
    ) * econ.gas_emission_factor_tco2_per_mwh_th
    # Negative net_site_elec_mwh = net electricity import (adds grid CO2); positive = export credit
    net_elec_co2 = -net_site_elec_mwh * econ.grid_emission_factor_tco2_per_mwh_e
    total_co2 = aux_boiler_co2 + net_elec_co2

    return {
        "total_cost_eur": total_cost_eur,
        "economics": {
            "net_electricity_cost_eur": net_elec_cost_eur,
            "orc_export_revenue_eur": orc_export_rev_eur,
            "esp_and_hp_electricity_cost_eur": esp_and_hp_cost_eur,
            "aux_hp_electricity_cost_eur": aux_hp_elec_cost_eur,
            "aux_hp_vom_cost_eur": aux_hp_vom_cost_eur,
            "aux_boiler_fuel_cost_eur": aux_boiler_fuel_cost_eur,
            "aux_boiler_carbon_cost_eur": aux_boiler_carbon_cost_eur,
            "aux_boiler_vom_cost_eur": aux_boiler_vom_cost_eur,
            "brine_vom_cost_eur": brine_vom_cost_eur,
            "orc_vom_cost_eur": orc_vom_cost_eur,
            "tes_throughput_cost_eur": tes_cost_eur,
            "reconciled_net_cost_eur": reconciled_cost_eur,
            "parity_error_eur": parity_error_eur,
        },
        "energy": {
            "heat_demand_mwh_th": demand_total_mwh,
            "geothermal_direct_heat_mwh_th": geo_direct_mwh,
            "geothermal_series_heat_mwh_th": geo_series_mwh,
            "geothermal_total_heat_mwh_th": geo_total_mwh,
            "aux_boiler_heat_mwh_th": aux_boiler_mwh,
            "aux_hp_heat_mwh_th": aux_hp_mwh,
            "tes_charge_mwh_th": tes_charge_mwh,
            "tes_discharge_mwh_th": tes_discharge_mwh,
            "tes_standby_loss_mwh_th": tes_standby_loss_mwh,
            "orc_gross_electricity_mwh_e": orc_gross_mwh,
            "orc_cooling_parasitic_mwh_e": orc_cool_mwh,
            "esp_parasitic_electricity_mwh_e": esp_mwh,
            "hp_boost_electricity_mwh_e": hp_boost_mwh,
            "aux_hp_electricity_mwh_e": aux_hp_elec_mwh,
            "orc_net_plant_electricity_mwh_e": orc_net_plant_mwh,
            "net_site_electricity_mwh_e": net_site_elec_mwh,
            "total_brine_pumped_m3": total_brine_m3,
        },
        "emissions": {
            "aux_boiler_co2_tco2e": aux_boiler_co2,
            "net_electricity_co2_tco2e": net_elec_co2,
            "total_co2_tco2e": total_co2,
        },
        "soc_terminal_mwh_th": soc[-1],
    }


def _parse_configs(
    payload: Mapping[str, object],
) -> tuple[
    _DoubletConfig,
    _OrcConfig,
    _DistrictHeatingConfig,
    _AuxiliaryConfig,
    _TesConfig,
    _EconomicsConfig,
    bool,
]:
    doublet_raw = _require_mapping(payload.get("doublet", {}), "doublet")
    orc_raw = _require_mapping(payload.get("orc", {}), "orc")
    dh_raw = _require_mapping(payload.get("district_heating", {}), "district_heating")
    aux_raw = _require_mapping(payload.get("auxiliary", {}), "auxiliary")
    tes_raw = _require_mapping(payload.get("tes", {}), "tes")
    econ_raw = _require_mapping(payload.get("economics", {}), "economics")
    opt_raw = _require_mapping(payload.get("options", {}), "options")

    doublet = _DoubletConfig(
        production_temp_c=_require_finite_float(
            doublet_raw.get("production_temp_c", _DEFAULT_PRODUCTION_TEMP_C),
            "doublet.production_temp_c",
            min_value=10.0,
            max_value=250.0,
        ),
        min_reinjection_temp_c=_require_finite_float(
            doublet_raw.get("min_reinjection_temp_c", _DEFAULT_MIN_REINJECTION_TEMP_C),
            "doublet.min_reinjection_temp_c",
            min_value=5.0,
            max_value=240.0,
        ),
        max_flow_rate_m3_h=_require_finite_float(
            doublet_raw.get("max_flow_rate_m3_h", _DEFAULT_MAX_FLOW_RATE_M3_H),
            "doublet.max_flow_rate_m3_h",
            min_value=0.0,
        ),
        salinity_ppm=_require_finite_float(
            doublet_raw.get("salinity_ppm", _DEFAULT_SALINITY_PPM),
            "doublet.salinity_ppm",
            min_value=0.0,
            max_value=350_000.0,
        ),
        pressure_mpa=_require_finite_float(
            doublet_raw.get("pressure_mpa", _DEFAULT_PRESSURE_MPA),
            "doublet.pressure_mpa",
            min_value=0.1,
            max_value=60.0,
        ),
        static_pressure_drop_bar=_require_finite_float(
            doublet_raw.get("static_pressure_drop_bar", _DEFAULT_STATIC_DP_BAR),
            "doublet.static_pressure_drop_bar",
            min_value=0.0,
        ),
        reservoir_resistance_bar_per_m3_h=_require_finite_float(
            doublet_raw.get(
                "reservoir_resistance_bar_per_m3_h",
                _DEFAULT_RESERVOIR_RES_BAR_PER_M3_H,
            ),
            "doublet.reservoir_resistance_bar_per_m3_h",
            min_value=0.0,
        ),
        friction_coeff_bar_per_m3_h2=_require_finite_float(
            doublet_raw.get(
                "friction_coeff_bar_per_m3_h2",
                _DEFAULT_FRICTION_COEFF_BAR_PER_M3_H2,
            ),
            "doublet.friction_coeff_bar_per_m3_h2",
            min_value=0.0,
        ),
        esp_efficiency=_require_finite_float(
            doublet_raw.get("esp_efficiency", _DEFAULT_ESP_EFFICIENCY),
            "doublet.esp_efficiency",
            strictly_positive=True,
            max_value=1.0,
        ),
        flow_segments=_require_int(
            doublet_raw.get("flow_segments", _DEFAULT_FLOW_SEGMENTS),
            "doublet.flow_segments",
            min_value=1,
            max_value=64,
        ),
        brine_vom_eur_per_m3=_require_finite_float(
            doublet_raw.get("brine_vom_eur_per_m3", _DEFAULT_BRINE_VOM_EUR_PER_M3),
            "doublet.brine_vom_eur_per_m3",
            min_value=0.0,
        ),
    )

    raw_mode = orc_raw.get("cogeneration_mode", "parallel")
    if raw_mode not in ("parallel", "series"):
        raise ValueError(
            f"orc.cogeneration_mode must be 'parallel' or 'series', got {raw_mode!r}"
        )
    cogeneration_mode: CogenerationMode = raw_mode
    orc = _OrcConfig(
        enabled=_require_bool(orc_raw.get("enabled", True), "orc.enabled"),
        cogeneration_mode=cogeneration_mode,
        carnot_fraction=_require_finite_float(
            orc_raw.get("carnot_fraction", _DEFAULT_ORC_CARNOT_FRACTION),
            "orc.carnot_fraction",
            strictly_positive=True,
            max_value=0.95,
        ),
        condenser_approach_k=_require_finite_float(
            orc_raw.get("condenser_approach_k", _DEFAULT_ORC_CONDENSER_APPROACH_K),
            "orc.condenser_approach_k",
            strictly_positive=True,
            max_value=50.0,
        ),
        pinch_point_k=_require_finite_float(
            orc_raw.get("pinch_point_k", _DEFAULT_PINCH_POINT_K),
            "orc.pinch_point_k",
            strictly_positive=True,
            max_value=30.0,
        ),
        max_efficiency=_require_finite_float(
            orc_raw.get("max_efficiency", _DEFAULT_ORC_MAX_EFFICIENCY),
            "orc.max_efficiency",
            strictly_positive=True,
            max_value=0.6,
        ),
        min_brine_inlet_c=_require_finite_float(
            orc_raw.get("min_brine_inlet_c", _DEFAULT_ORC_MIN_BRINE_INLET_C),
            "orc.min_brine_inlet_c",
            min_value=30.0,
            max_value=200.0,
        ),
        cooling_parasitic_th_fraction=_require_finite_float(
            orc_raw.get(
                "cooling_parasitic_th_fraction",
                _DEFAULT_ORC_COOLING_PARASITIC_TH_FRACTION,
            ),
            "orc.cooling_parasitic_th_fraction",
            min_value=0.0,
            max_value=0.3,
        ),
        vom_eur_per_mwh_e=_require_finite_float(
            orc_raw.get("vom_eur_per_mwh_e", _DEFAULT_ORC_VOM_EUR_PER_MWH_E),
            "orc.vom_eur_per_mwh_e",
            min_value=0.0,
        ),
    )

    dh = _DistrictHeatingConfig(
        hx_effectiveness=_require_finite_float(
            dh_raw.get("hx_effectiveness", _DEFAULT_HX_EFFECTIVENESS),
            "district_heating.hx_effectiveness",
            strictly_positive=True,
            max_value=1.0,
        ),
        hp_boost_enabled=_require_bool(
            dh_raw.get("hp_boost_enabled", True),
            "district_heating.hp_boost_enabled",
        ),
        hp_carnot_fraction=_require_finite_float(
            dh_raw.get("hp_carnot_fraction", _DEFAULT_HP_CARNOT_FRACTION),
            "district_heating.hp_carnot_fraction",
            strictly_positive=True,
            max_value=0.9,
        ),
    )

    aux = _AuxiliaryConfig(
        boiler_max_mw_th=_require_finite_float(
            aux_raw.get("boiler_max_mw_th", _DEFAULT_BOILER_MAX_MW_TH),
            "auxiliary.boiler_max_mw_th",
            min_value=0.0,
        ),
        boiler_efficiency=_require_finite_float(
            aux_raw.get("boiler_efficiency", _DEFAULT_BOILER_EFFICIENCY),
            "auxiliary.boiler_efficiency",
            strictly_positive=True,
            max_value=1.05,
        ),
        boiler_vom_eur_per_mwh_th=_require_finite_float(
            aux_raw.get(
                "boiler_vom_eur_per_mwh_th", _DEFAULT_BOILER_VOM_EUR_PER_MWH_TH
            ),
            "auxiliary.boiler_vom_eur_per_mwh_th",
            min_value=0.0,
        ),
        aux_hp_max_mw_th=_require_finite_float(
            aux_raw.get("aux_hp_max_mw_th", _DEFAULT_AUX_HP_MAX_MW_TH),
            "auxiliary.aux_hp_max_mw_th",
            min_value=0.0,
        ),
        aux_hp_cop=_require_finite_float(
            aux_raw.get("aux_hp_cop", _DEFAULT_AUX_HP_COP),
            "auxiliary.aux_hp_cop",
            min_value=1.0,
            max_value=10.0,
        ),
        aux_hp_vom_eur_per_mwh_th=_require_finite_float(
            aux_raw.get(
                "aux_hp_vom_eur_per_mwh_th", _DEFAULT_AUX_HP_VOM_EUR_PER_MWH_TH
            ),
            "auxiliary.aux_hp_vom_eur_per_mwh_th",
            min_value=0.0,
        ),
    )

    tes_cap = _require_finite_float(
        tes_raw.get("capacity_mwh_th", _DEFAULT_TES_CAPACITY_MWH_TH),
        "tes.capacity_mwh_th",
        min_value=0.0,
    )
    tes_min = _require_finite_float(
        tes_raw.get("min_soc_mwh_th", _DEFAULT_TES_MIN_SOC_MWH_TH),
        "tes.min_soc_mwh_th",
        min_value=0.0,
        max_value=tes_cap,
    )
    tes_init = _require_finite_float(
        tes_raw.get("initial_soc_mwh_th", _DEFAULT_TES_INITIAL_SOC_MWH_TH),
        "tes.initial_soc_mwh_th",
        min_value=tes_min,
        max_value=tes_cap,
    )
    raw_term_min = tes_raw.get("terminal_min_soc_mwh_th")
    raw_term_max = tes_raw.get("terminal_max_soc_mwh_th")
    tes_term_min = (
        tes_min
        if raw_term_min is None
        else _require_finite_float(
            raw_term_min,
            "tes.terminal_min_soc_mwh_th",
            min_value=tes_min,
            max_value=tes_cap,
        )
    )
    tes_term_max = (
        tes_cap
        if raw_term_max is None
        else _require_finite_float(
            raw_term_max,
            "tes.terminal_max_soc_mwh_th",
            min_value=tes_min,
            max_value=tes_cap,
        )
    )
    if tes_term_min > tes_term_max:
        raise ValueError(
            f"tes.terminal_min_soc_mwh_th ({tes_term_min}) must be <= "
            f"tes.terminal_max_soc_mwh_th ({tes_term_max})"
        )

    tes = _TesConfig(
        capacity_mwh_th=tes_cap,
        min_soc_mwh_th=tes_min,
        initial_soc_mwh_th=tes_init,
        terminal_min_soc_mwh_th=tes_term_min,
        terminal_max_soc_mwh_th=tes_term_max,
        max_charge_mw_th=_require_finite_float(
            tes_raw.get("max_charge_mw_th", _DEFAULT_TES_MAX_CHARGE_MW_TH),
            "tes.max_charge_mw_th",
            min_value=0.0,
        ),
        max_discharge_mw_th=_require_finite_float(
            tes_raw.get("max_discharge_mw_th", _DEFAULT_TES_MAX_DISCHARGE_MW_TH),
            "tes.max_discharge_mw_th",
            min_value=0.0,
        ),
        charge_efficiency=_require_finite_float(
            tes_raw.get("charge_efficiency", _DEFAULT_TES_EFFICIENCY),
            "tes.charge_efficiency",
            strictly_positive=True,
            max_value=1.0,
        ),
        discharge_efficiency=_require_finite_float(
            tes_raw.get("discharge_efficiency", _DEFAULT_TES_EFFICIENCY),
            "tes.discharge_efficiency",
            strictly_positive=True,
            max_value=1.0,
        ),
        standby_loss_per_hour=_require_finite_float(
            tes_raw.get("standby_loss_per_hour", _DEFAULT_TES_STANDBY_LOSS_PER_HOUR),
            "tes.standby_loss_per_hour",
            min_value=0.0,
            max_value=1.0,
        ),
        throughput_cost_eur_per_mwh_th=_require_finite_float(
            tes_raw.get(
                "throughput_cost_eur_per_mwh_th",
                _DEFAULT_TES_THROUGHPUT_COST_EUR_PER_MWH_TH,
            ),
            "tes.throughput_cost_eur_per_mwh_th",
            min_value=0.0,
        ),
    )

    econ = _EconomicsConfig(
        gas_price_eur_per_mwh=_require_finite_float(
            econ_raw.get("gas_price_eur_per_mwh", _DEFAULT_GAS_PRICE_EUR_PER_MWH),
            "economics.gas_price_eur_per_mwh",
            min_value=0.0,
        ),
        carbon_price_eur_per_tco2=_require_finite_float(
            econ_raw.get(
                "carbon_price_eur_per_tco2", _DEFAULT_CARBON_PRICE_EUR_PER_TCO2
            ),
            "economics.carbon_price_eur_per_tco2",
            min_value=0.0,
        ),
        grid_import_fee_eur_per_mwh=_require_finite_float(
            econ_raw.get(
                "grid_import_fee_eur_per_mwh", _DEFAULT_GRID_IMPORT_FEE_EUR_PER_MWH
            ),
            "economics.grid_import_fee_eur_per_mwh",
            min_value=0.0,
        ),
        gas_emission_factor_tco2_per_mwh_th=_require_finite_float(
            econ_raw.get(
                "gas_emission_factor_tco2_per_mwh_th",
                _DEFAULT_GAS_EF_TCO2_PER_MWH_TH,
            ),
            "economics.gas_emission_factor_tco2_per_mwh_th",
            min_value=0.0,
        ),
        grid_emission_factor_tco2_per_mwh_e=_require_finite_float(
            econ_raw.get(
                "grid_emission_factor_tco2_per_mwh_e",
                _DEFAULT_GRID_EF_TCO2_PER_MWH_E,
            ),
            "economics.grid_emission_factor_tco2_per_mwh_e",
            min_value=0.0,
        ),
        capex_eur=_require_finite_float(
            econ_raw.get("capex_eur", _DEFAULT_CAPEX_EUR),
            "economics.capex_eur",
            min_value=0.0,
        ),
        fixed_om_eur_per_year=_require_finite_float(
            econ_raw.get("fixed_om_eur_per_year", _DEFAULT_FIXED_OM_EUR_PER_YEAR),
            "economics.fixed_om_eur_per_year",
            min_value=0.0,
        ),
        discount_rate=_require_finite_float(
            econ_raw.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
            "economics.discount_rate",
            min_value=0.0,
            max_value=0.5,
        ),
        project_lifetime_years=_require_int(
            econ_raw.get("project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS),
            "economics.project_lifetime_years",
            min_value=1,
            max_value=100,
        ),
    )

    include_timeseries = _require_bool(
        opt_raw.get("include_timeseries", True),
        "options.include_timeseries",
    )
    return doublet, orc, dh, aux, tes, econ, include_timeseries


def optimize_geothermal_orc_dispatch(
    payload: Mapping[str, object],
) -> dict[str, object]:
    """Co-optimize deep-doublet geothermal, binary ORC, auxiliary boiler/HP, and TES.

    Solves the multi-horizon convex piecewise-linear dispatch problem to global
    optimality in ``O(T log T)`` via a two-heap Slope Trick Bellman DP with scale
    renormalization and exact ``gamma == 0`` handling, and compares against a
    heat-only baseline confined to the exact backward terminal TES feasibility
    envelope.

    Args:
        payload: Nested mapping with ``time_series`` (required: ``heat_demand_mw_th``,
            ``electricity_price_eur_per_mwh``, ``ambient_temp_c``; optional:
            ``dt_hours``, ``dh_supply_temp_c``, ``dh_return_temp_c``,
            ``brine_prod_temp_c``, ``gas_price_eur_per_mwh``) and optional config
            sections ``doublet``, ``orc``, ``district_heating``, ``auxiliary``,
            ``tes``, ``economics``, ``options``. Caller payload is never mutated.

    Returns:
        Dict with ``horizon_steps``, ``total_hours``, ``cogeneration_mode``,
        ``optimized``, ``baseline``, and ``kpis``.
    """
    root = _require_mapping(payload, "payload")
    if "time_series" not in root:
        raise ValueError("time_series section is required")
    ts_raw = _require_mapping(root["time_series"], "time_series")

    for req_key in (
        "heat_demand_mw_th",
        "electricity_price_eur_per_mwh",
        "ambient_temp_c",
    ):
        if req_key not in ts_raw:
            raise ValueError(f"time_series.{req_key} is required")

    doublet, orc, dh, aux, tes, econ, include_timeseries = _parse_configs(root)

    demand_mw = _require_series(
        ts_raw["heat_demand_mw_th"],
        "time_series.heat_demand_mw_th",
        min_value=0.0,
    )
    horizon = len(demand_mw)

    elec_prices = _require_series(
        ts_raw["electricity_price_eur_per_mwh"],
        "time_series.electricity_price_eur_per_mwh",
        expected_len=horizon,
    )
    ambient_temps = _resolve_series_or_scalar(
        ts_raw["ambient_temp_c"],
        "time_series.ambient_temp_c",
        horizon,
        default=10.0,
        min_value=-50.0,
        max_value=60.0,
    )
    dt_hours = _resolve_series_or_scalar(
        ts_raw.get("dt_hours"),
        "time_series.dt_hours",
        horizon,
        default=1.0,
        strictly_positive=True,
    )
    dh_supply_temps = _resolve_series_or_scalar(
        ts_raw.get("dh_supply_temp_c"),
        "time_series.dh_supply_temp_c",
        horizon,
        default=_DEFAULT_DH_SUPPLY_TEMP_C,
        min_value=20.0,
        max_value=150.0,
    )
    dh_return_temps = _resolve_series_or_scalar(
        ts_raw.get("dh_return_temp_c"),
        "time_series.dh_return_temp_c",
        horizon,
        default=_DEFAULT_DH_RETURN_TEMP_C,
        min_value=10.0,
        max_value=140.0,
    )
    brine_prod_temps = _resolve_series_or_scalar(
        ts_raw.get("brine_prod_temp_c"),
        "time_series.brine_prod_temp_c",
        horizon,
        default=doublet.production_temp_c,
        min_value=10.0,
        max_value=250.0,
    )
    gas_prices = _resolve_series_or_scalar(
        ts_raw.get("gas_price_eur_per_mwh"),
        "time_series.gas_price_eur_per_mwh",
        horizon,
        default=econ.gas_price_eur_per_mwh,
        min_value=0.0,
    )

    for idx in range(horizon):
        if dh_supply_temps[idx] <= dh_return_temps[idx]:
            raise ValueError(
                f"dh_supply_temp_c[{idx}] ({dh_supply_temps[idx]}) must exceed "
                f"dh_return_temp_c[{idx}] ({dh_return_temps[idx]})"
            )

    segments = _build_flow_segments(doublet)
    demand_mwh_list = [demand_mw[t] * dt_hours[t] for t in range(horizon)]
    retention_base = 1.0 - tes.standby_loss_per_hour
    gammas = [
        0.0 if retention_base == 0.0 else (retention_base ** dt_hours[t])
        for t in range(horizon)
    ]

    models: list[_StepSupplyModel] = []
    phi_steps: list[tuple[float, float, tuple[tuple[float, float], ...]]] = []
    delta_s_bounds: list[tuple[float, float]] = []

    for t in range(horizon):
        model = _build_step_supply_model(
            dt_hours=dt_hours[t],
            elec_price=elec_prices[t],
            gas_price=gas_prices[t],
            t_ambient_c=ambient_temps[t],
            t_brine_in_c=brine_prod_temps[t],
            t_dh_supply_c=dh_supply_temps[t],
            t_dh_return_c=dh_return_temps[t],
            doublet=doublet,
            orc=orc,
            dh=dh,
            aux=aux,
            econ=econ,
            segments=segments,
        )
        models.append(model)
        phi_t = _build_step_phi_segments(model, demand_mwh_list[t], tes)
        phi_steps.append(phi_t)
        delta_s_bounds.append((phi_t[0], phi_t[1]))

    # Exact backward feasibility check & envelope (guarantees baseline feasibility)
    env_min, env_max = _compute_backward_feasibility_envelope(
        delta_s_bounds, gammas, tes
    )

    # Exact O(T log T) two-heap Slope Trick DP
    opt_soc, _opt_ds, opt_charge, opt_discharge = _solve_slope_trick_dp(
        phi_steps, gammas, tes
    )
    opt_dispatches = [
        _reconstruct_optimal_step(
            model=models[t],
            heat_supply_mwh_th=demand_mwh_list[t] + opt_charge[t] - opt_discharge[t],
            tes_charge_mwh=opt_charge[t],
            tes_discharge_mwh=opt_discharge[t],
            tes_throughput_cost_eur_per_mwh=tes.throughput_cost_eur_per_mwh_th,
        )
        for t in range(horizon)
    ]

    # Heat-only baseline confined to exact backward feasibility envelope
    base_dispatches, base_soc = _run_baseline_dispatch(
        models=models,
        demand_mwh_list=demand_mwh_list,
        delta_s_bounds=delta_s_bounds,
        gammas=gammas,
        tes=tes,
        env_min=env_min,
        env_max=env_max,
    )

    total_hours = math.fsum(dt_hours)
    opt_agg = _aggregate_run(
        opt_dispatches, demand_mwh_list, gammas, opt_soc, aux, econ
    )
    base_agg = _aggregate_run(
        base_dispatches, demand_mwh_list, gammas, base_soc, aux, econ
    )

    opt_cost = _require_finite_float(opt_agg["total_cost_eur"], "opt_cost")
    base_cost = _require_finite_float(base_agg["total_cost_eur"], "base_cost")
    net_savings = base_cost - opt_cost
    cost_reduction_pct = (
        (net_savings / abs(base_cost) * 100.0) if abs(base_cost) > 1e-12 else 0.0
    )

    opt_energy = _require_mapping(opt_agg["energy"], "opt_energy")
    opt_econ = _require_mapping(opt_agg["economics"], "opt_econ")
    opt_emis = _require_mapping(opt_agg["emissions"], "opt_emis")
    base_emis = _require_mapping(base_agg["emissions"], "base_emis")

    demand_total_mwh = _require_finite_float(
        opt_energy["heat_demand_mwh_th"], "demand_total"
    )
    geo_total_mwh = _require_finite_float(
        opt_energy["geothermal_total_heat_mwh_th"], "geo_total"
    )
    aux_boiler_mwh = _require_finite_float(
        opt_energy["aux_boiler_heat_mwh_th"], "aux_boiler"
    )
    aux_hp_mwh = _require_finite_float(opt_energy["aux_hp_heat_mwh_th"], "aux_hp")
    total_supplied_heat = math.fsum((geo_total_mwh, aux_boiler_mwh, aux_hp_mwh))
    geo_share_pct = (
        (geo_total_mwh / total_supplied_heat * 100.0)
        if total_supplied_heat > 0.0
        else 0.0
    )

    orc_gross_mwh = _require_finite_float(
        opt_energy["orc_gross_electricity_mwh_e"], "orc_gross"
    )
    orc_net_mwh = _require_finite_float(
        opt_energy["orc_net_plant_electricity_mwh_e"], "orc_net"
    )
    esp_mwh = _require_finite_float(
        opt_energy["esp_parasitic_electricity_mwh_e"], "esp"
    )
    annual_scale = _HOURS_PER_YEAR / total_hours
    orc_net_mwh_per_year = orc_net_mwh * annual_scale

    total_geo_useful_mwh = geo_total_mwh + orc_gross_mwh
    esp_share_pct = (
        (esp_mwh / total_geo_useful_mwh * 100.0) if total_geo_useful_mwh > 0.0 else 0.0
    )
    esp_share_of_orc_pct = (
        (esp_mwh / orc_gross_mwh * 100.0) if orc_gross_mwh > 0.0 else 0.0
    )
    esp_share_of_heat_pct = (
        (esp_mwh / geo_total_mwh * 100.0) if geo_total_mwh > 0.0 else 0.0
    )

    lcoh_opt = _compute_lcoh(opt_cost, total_hours, demand_total_mwh, econ)
    lcoh_base = _compute_lcoh(base_cost, total_hours, demand_total_mwh, econ)

    # Pure natural-gas boiler reference CO2 for meeting identical district heat demand
    ref_gas_co2 = (
        demand_total_mwh / aux.boiler_efficiency
    ) * econ.gas_emission_factor_tco2_per_mwh_th
    opt_co2 = _require_finite_float(opt_emis["total_co2_tco2e"], "opt_co2")
    base_co2 = _require_finite_float(base_emis["total_co2_tco2e"], "base_co2")
    avoided_gas_co2 = ref_gas_co2 - opt_co2
    co2_reduction_vs_baseline = base_co2 - opt_co2

    orc_curtailed_hours = math.fsum(
        dt_hours[t]
        for t in range(horizon)
        if orc.enabled
        and elec_prices[t] <= 0.0
        and opt_dispatches[t].orc_gross_mwh_e <= 1e-12
    )
    min_t_inj = min(d.reinjection_temp_c for d in opt_dispatches)
    parity_error = _require_finite_float(opt_econ["parity_error_eur"], "parity_error")

    optimized_section: dict[str, object] = dict(opt_agg)
    if include_timeseries:
        optimized_section["dispatch"] = {
            "dt_hours": list(dt_hours),
            "soc_mwh_th": opt_soc,
            "tes_charge_mw_th": [
                opt_dispatches[t].tes_charge_mwh_th / dt_hours[t]
                for t in range(horizon)
            ],
            "tes_discharge_mw_th": [
                opt_dispatches[t].tes_discharge_mwh_th / dt_hours[t]
                for t in range(horizon)
            ],
            "brine_flow_total_m3_h": [d.brine_flow_total_m3_h for d in opt_dispatches],
            "brine_flow_dh_m3_h": [d.brine_flow_dh_m3_h for d in opt_dispatches],
            "brine_flow_orc_m3_h": [d.brine_flow_orc_m3_h for d in opt_dispatches],
            "brine_flow_series_m3_h": [
                d.brine_flow_series_m3_h for d in opt_dispatches
            ],
            "geothermal_heat_mw_th": [
                (d.geothermal_direct_heat_mwh_th + d.geothermal_series_heat_mwh_th)
                / d.dt_hours
                for d in opt_dispatches
            ],
            "aux_boiler_heat_mw_th": [
                d.aux_boiler_heat_mwh_th / d.dt_hours for d in opt_dispatches
            ],
            "aux_hp_heat_mw_th": [
                d.aux_hp_heat_mwh_th / d.dt_hours for d in opt_dispatches
            ],
            "orc_gross_mw_e": [d.orc_gross_mwh_e / d.dt_hours for d in opt_dispatches],
            "orc_cooling_mw_e": [
                d.orc_cooling_mwh_e / d.dt_hours for d in opt_dispatches
            ],
            "esp_power_mw_e": [d.esp_mwh_e / d.dt_hours for d in opt_dispatches],
            "hp_boost_mw_e": [d.hp_boost_mwh_e / d.dt_hours for d in opt_dispatches],
            "aux_hp_mw_e": [d.aux_hp_mwh_e / d.dt_hours for d in opt_dispatches],
            "net_electricity_mw_e": [
                d.net_electricity_mwh_e / d.dt_hours for d in opt_dispatches
            ],
            "reinjection_temp_c": [d.reinjection_temp_c for d in opt_dispatches],
            "step_cost_eur": [d.step_cost_eur for d in opt_dispatches],
        }

    baseline_section: dict[str, object] = {"mode": "heat_only_fixed_flow", **base_agg}

    return {
        "horizon_steps": horizon,
        "total_hours": total_hours,
        "cogeneration_mode": orc.cogeneration_mode,
        "optimized": optimized_section,
        "baseline": baseline_section,
        "kpis": {
            "optimized_cost_eur": opt_cost,
            "baseline_cost_eur": base_cost,
            "net_savings_eur": net_savings,
            "cost_reduction_pct": cost_reduction_pct,
            "geothermal_heat_share_pct": geo_share_pct,
            "orc_gross_electricity_mwh": orc_gross_mwh,
            "orc_net_electricity_mwh": orc_net_mwh,
            "orc_net_electricity_mwh_per_year": orc_net_mwh_per_year,
            "esp_parasitic_electricity_mwh": esp_mwh,
            "esp_parasitic_share_pct": esp_share_pct,
            "esp_parasitic_share_of_orc_pct": esp_share_of_orc_pct,
            "esp_parasitic_share_of_heat_pct": esp_share_of_heat_pct,
            "lcoh_eur_per_mwh_th": lcoh_opt,
            "baseline_lcoh_eur_per_mwh_th": lcoh_base,
            "reference_natural_gas_co2_tco2e": ref_gas_co2,
            "avoided_natural_gas_co2_tco2e": avoided_gas_co2,
            "co2_reduction_vs_baseline_tco2e": co2_reduction_vs_baseline,
            "orc_curtailed_hours": orc_curtailed_hours,
            "min_reinjection_temp_c": min_t_inj,
            "dispatch_economics_parity_error_eur": parity_error,
        },
    }
