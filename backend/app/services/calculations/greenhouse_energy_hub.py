"""Dutch horticultural greenhouse multi-energy hub pure calculation engine.

Pure calculation module (no DB access, no network/file IO, no side effects).
All public functions are deterministic: dict in / dict out, using ``math.fsum``
for all multi-step accumulations and Neumaier compensated summation for buffer
energy state so 8,760h and 35,040-step conservation holds within ``1e-9``.

Models the coupled Dutch *glastuinbouw* multi-energy hub:
1. Greenhouse thermal envelope with conductive cover loss, night/low-irradiance
   thermal screen U-value reduction, air-exchange ventilation loss, solar heat
   gain, and internal sensible heat gain from active LED grow lighting.
2. Agronomic Photosynthetically Active Radiation (PAR / PPFD) and Daily Light
   Integral (DLI) with price-responsive LED photoperiod shifting vs. a fixed
   uniform baseline schedule.
3. Multi-carrier hub dispatch co-optimizing gas CHP (power + heat + purified
   flue-gas CO2), insulated hot-water thermal buffer with exact exponential
   standby decay, electric heat pump (fixed or ambient Carnot-scaled COP),
   auxiliary gas boiler, and purchased liquid pure CO2 dosing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Numerical & physical constants
# ---------------------------------------------------------------------------
_EPS: float = 1e-12
_CONSERVATION_TOL: float = 1e-9
_HOURS_PER_DAY: float = 24.0
_SECONDS_PER_HOUR: float = 3600.0
_KELVIN_OFFSET: float = 273.15
_MIN_CARNOT_DELTA_K: float = 5.0

# Default Dutch Venlo greenhouse thermal & lighting constants
_DEFAULT_FLOOR_AREA_M2: float = 10_000.0
_DEFAULT_AVERAGE_HEIGHT_M: float = 5.5
_DEFAULT_COVER_U_VALUE_W_M2K: float = 5.8
_DEFAULT_COVER_AREA_RATIO: float = 1.0
_DEFAULT_SCREEN_U_REDUCTION: float = 0.40
_DEFAULT_SCREEN_IRRADIANCE_THRESHOLD_W_M2: float = 15.0
_DEFAULT_SOLAR_TRANSMITTANCE: float = 0.75
_DEFAULT_SOLAR_HEAT_FRACTION: float = 1.0
_DEFAULT_AIR_CHANGES_PER_HOUR: float = 0.5
_DEFAULT_AIR_DENSITY_KG_M3: float = 1.2
_DEFAULT_AIR_SPECIFIC_HEAT_KJ_KGK: float = 1.005
_DEFAULT_INDOOR_TEMP_SETPOINT_C: float = 20.0

_DEFAULT_LED_MAX_KW: float = 1_000.0
_DEFAULT_LED_PPE_UMOL_PER_J: float = 3.2
_DEFAULT_LED_HEAT_FRACTION: float = 0.85
_DEFAULT_PAR_FRACTION: float = 0.45
_DEFAULT_SOLAR_PPFD_PER_W: float = 4.57
_DEFAULT_DLI_TARGET_MOL_M2_DAY: float = 18.0
_DEFAULT_PHOTOPERIOD_START_HOUR: float = 4.0
_DEFAULT_PHOTOPERIOD_END_HOUR: float = 22.0

# Default energy hub asset & tariff constants
_DEFAULT_GAS_PRICE_EUR_PER_KWH: float = 0.06
_DEFAULT_GRID_CO2_KG_PER_KWH: float = 0.389  # NL grid emission factor
_DEFAULT_GAS_CO2_KG_PER_KWH_FUEL: float = 0.202  # Natural gas LHV factor
_DEFAULT_CHP_ETA_ELEC: float = 0.42
_DEFAULT_CHP_ETA_TH: float = 0.48
_DEFAULT_CHP_FLUE_CO2_CAPTURE_EFF: float = 0.85
_DEFAULT_CHP_OM_EUR_PER_KWH_E: float = 0.015

_DEFAULT_BUFFER_STANDBY_LOSS_PER_HOUR: float = 0.002
_DEFAULT_BUFFER_SOC_MIN: float = 0.05
_DEFAULT_BUFFER_SOC_MAX: float = 0.95
_DEFAULT_BUFFER_SOC_INIT: float = 0.50

_DEFAULT_HP_COP_NOMINAL: float = 3.5
_DEFAULT_HP_COP_MIN: float = 1.5
_DEFAULT_HP_COP_MAX: float = 6.0
_DEFAULT_HP_REF_OUTDOOR_TEMP_C: float = 7.0
_DEFAULT_HP_SUPPLY_TEMP_C: float = 45.0

_DEFAULT_BOILER_ETA: float = 0.95
_DEFAULT_PURE_CO2_EUR_PER_KG: float = 0.20

_MAX_LOOKAHEAD_HOURS: float = 48.0


# ---------------------------------------------------------------------------
# Internal typed configuration containers
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _GreenhouseParams:
    floor_area_m2: float
    average_height_m: float
    cover_u_value_w_m2k: float
    cover_area_ratio: float
    screen_u_reduction: float
    screen_irradiance_threshold_w_m2: float
    solar_transmittance: float
    solar_heat_fraction: float
    air_changes_per_hour: float
    air_density_kg_m3: float
    air_specific_heat_kj_kgk: float
    co2_dosing_g_per_m2_h: float


@dataclass(frozen=True)
class _LightingParams:
    led_max_kw: float
    led_ppe_umol_per_j: float
    led_heat_fraction: float
    par_fraction: float
    solar_ppfd_per_w: float
    dli_target_mol_m2_day: float
    photoperiod_start_hour: float
    photoperiod_end_hour: float


@dataclass(frozen=True)
class _ChpParams:
    p_elec_max_kw: float
    eta_elec: float
    eta_th: float
    gas_co2_kg_per_kwh_fuel: float
    flue_co2_capture_eff: float
    om_eur_per_kwh_e: float

    @property
    def heat_to_power_ratio(self) -> float:
        return self.eta_th / self.eta_elec

    @property
    def co2_kg_per_kwh_e(self) -> float:
        return (
            self.gas_co2_kg_per_kwh_fuel * self.flue_co2_capture_eff
        ) / self.eta_elec


@dataclass(frozen=True)
class _BufferParams:
    capacity_kwh_th: float
    max_charge_kw_th: float
    max_discharge_kw_th: float
    standby_loss_per_hour: float
    soc_min: float
    soc_max: float
    soc_init: float


@dataclass(frozen=True)
class _HeatPumpParams:
    max_th_kw: float
    cop_nominal: float
    use_ambient_cop: bool
    cop_min: float
    cop_max: float
    ref_outdoor_temp_c: float
    supply_temp_c: float


@dataclass(frozen=True)
class _BoilerParams:
    eta_boiler: float
    max_th_kw: float | None
    gas_co2_kg_per_kwh_fuel: float


@dataclass(frozen=True)
class _Co2Params:
    pure_co2_eur_per_kg: float
    max_pure_co2_kg_per_hour: float | None


@dataclass
class _HubRunResult:
    screen_deployed: list[bool]
    effective_u_value_w_m2k: list[float]
    gross_heat_demand_kw: list[float]
    led_heat_gain_kw: list[float]
    heat_demand_kw: list[float]
    led_kw: list[float]
    aux_elec_kw: list[float]
    hp_cop: list[float]
    hp_elec_kw: list[float]
    hp_th_kw: list[float]
    chp_elec_kw: list[float]
    chp_th_kw: list[float]
    chp_fuel_kwh: list[float]
    aux_boiler_th_kw: list[float]
    buffer_charge_kw: list[float]
    buffer_discharge_kw: list[float]
    buffer_standby_loss_kwh: list[float]
    buffer_energy_kwh: list[float]
    buffer_soc: list[float]
    heat_dumped_kw: list[float]
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    co2_demand_kg: list[float]
    co2_from_chp_kg: list[float]
    co2_purchased_kg: list[float]
    co2_shortfall_kg: list[float]
    step_net_cost_eur: list[float]
    displaceable_blocks: list[list[tuple[float, float]]]
    buffer_energy_init_kwh: float
    buffer_energy_end_kwh: float
    net_cost_eur: float


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _snap_zero(value: float) -> float:
    """Snap sub-epsilon values and negative zero to exact 0.0."""
    if abs(value) < _EPS:
        return 0.0
    return value


def _snap_nonneg(value: float) -> float:
    """Clamp tiny negative numerical noise to 0.0."""
    if value <= _EPS:
        return 0.0
    return value


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping/dict")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _require_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number (booleans are not allowed)")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if strict_min and fval <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {fval})")
        if not strict_min and fval < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {fval})")
    if max_value is not None:
        if strict_max and fval >= max_value:
            raise ValueError(f"{name} must be < {max_value} (got {fval})")
        if not strict_max and fval > max_value:
            raise ValueError(f"{name} must be <= {max_value} (got {fval})")
    return fval


def _require_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) does not match horizon length ({expected_len})"
        )
    isfinite = math.isfinite
    out: list[float] = []
    append = out.append
    for idx, item in enumerate(value):
        if type(item) is float:
            fval = item
        elif isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(
                f"{name}[{idx}] must be a finite number (booleans are not allowed)"
            )
        else:
            fval = float(item)
        if not isfinite(fval):
            raise ValueError(f"{name}[{idx}] must be finite (got {item!r})")
        if min_value is not None and fval < min_value:
            raise ValueError(f"{name}[{idx}] must be >= {min_value} (got {fval})")
        if max_value is not None and fval > max_value:
            raise ValueError(f"{name}[{idx}] must be <= {max_value} (got {fval})")
        append(fval)
    return out


def _resolve_scalar_or_series(
    value: Any,
    name: str,
    n_steps: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number or sequence, not bool")
    if isinstance(value, (int, float)):
        scalar = _require_float(value, name, min_value=min_value, max_value=max_value)
        return [scalar] * n_steps
    return _require_series(
        value,
        name,
        expected_len=n_steps,
        min_value=min_value,
        max_value=max_value,
    )


def _validate_step_hours(raw: Any) -> tuple[float, int]:
    step_hours = _require_float(
        raw,
        "step_hours",
        min_value=0.0,
        max_value=_HOURS_PER_DAY,
        strict_min=True,
    )
    steps_per_day_float = _HOURS_PER_DAY / step_hours
    steps_per_day = round(steps_per_day_float)
    if steps_per_day <= 0 or abs(steps_per_day_float - steps_per_day) > 1e-9:
        raise ValueError(
            f"step_hours must evenly divide 24 hours (got step_hours={step_hours})"
        )
    return step_hours, steps_per_day


def _is_in_photoperiod(
    hour_of_day: float,
    start_hour: float,
    end_hour: float,
) -> bool:
    """Return whether ``hour_of_day`` falls in ``[start_hour, end_hour)``.

    Supports wraparound windows (e.g., 22:00 to 14:00) and full 24h windows
    (0.0 to 24.0).
    """
    h = hour_of_day % _HOURS_PER_DAY
    if abs(h - _HOURS_PER_DAY) < 1e-9 or abs(h) < 1e-9:
        h = 0.0
    if start_hour == 0.0 and end_hour == _HOURS_PER_DAY:
        return True
    if start_hour < end_hour:
        return (h + 1e-9 >= start_hour) and (h + 1e-9 < end_hour)
    # Wraparound window across midnight: [start_hour, 24) U [0, end_hour)
    return (h + 1e-9 >= start_hour) or (h + 1e-9 < end_hour)


def _parse_greenhouse(raw: Mapping[str, Any] | None) -> _GreenhouseParams:
    cfg = _require_mapping(raw, "greenhouse") if raw is not None else {}
    return _GreenhouseParams(
        floor_area_m2=_require_float(
            cfg.get("floor_area_m2", _DEFAULT_FLOOR_AREA_M2),
            "greenhouse.floor_area_m2",
            min_value=0.0,
            strict_min=True,
        ),
        average_height_m=_require_float(
            cfg.get("average_height_m", _DEFAULT_AVERAGE_HEIGHT_M),
            "greenhouse.average_height_m",
            min_value=0.0,
            strict_min=True,
        ),
        cover_u_value_w_m2k=_require_float(
            cfg.get("cover_u_value_w_m2k", _DEFAULT_COVER_U_VALUE_W_M2K),
            "greenhouse.cover_u_value_w_m2k",
            min_value=0.0,
            strict_min=True,
        ),
        cover_area_ratio=_require_float(
            cfg.get("cover_area_ratio", _DEFAULT_COVER_AREA_RATIO),
            "greenhouse.cover_area_ratio",
            min_value=0.0,
            strict_min=True,
        ),
        screen_u_reduction=_require_float(
            cfg.get("screen_u_reduction", _DEFAULT_SCREEN_U_REDUCTION),
            "greenhouse.screen_u_reduction",
            min_value=0.0,
            max_value=1.0,
            strict_max=True,
        ),
        screen_irradiance_threshold_w_m2=_require_float(
            cfg.get(
                "screen_irradiance_threshold_w_m2",
                _DEFAULT_SCREEN_IRRADIANCE_THRESHOLD_W_M2,
            ),
            "greenhouse.screen_irradiance_threshold_w_m2",
            min_value=0.0,
        ),
        solar_transmittance=_require_float(
            cfg.get("solar_transmittance", _DEFAULT_SOLAR_TRANSMITTANCE),
            "greenhouse.solar_transmittance",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        ),
        solar_heat_fraction=_require_float(
            cfg.get("solar_heat_fraction", _DEFAULT_SOLAR_HEAT_FRACTION),
            "greenhouse.solar_heat_fraction",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        ),
        air_changes_per_hour=_require_float(
            cfg.get("air_changes_per_hour", _DEFAULT_AIR_CHANGES_PER_HOUR),
            "greenhouse.air_changes_per_hour",
            min_value=0.0,
        ),
        air_density_kg_m3=_require_float(
            cfg.get("air_density_kg_m3", _DEFAULT_AIR_DENSITY_KG_M3),
            "greenhouse.air_density_kg_m3",
            min_value=0.0,
            strict_min=True,
        ),
        air_specific_heat_kj_kgk=_require_float(
            cfg.get("air_specific_heat_kj_kgk", _DEFAULT_AIR_SPECIFIC_HEAT_KJ_KGK),
            "greenhouse.air_specific_heat_kj_kgk",
            min_value=0.0,
            strict_min=True,
        ),
        co2_dosing_g_per_m2_h=_require_float(
            cfg.get("co2_dosing_g_per_m2_h", 0.0),
            "greenhouse.co2_dosing_g_per_m2_h",
            min_value=0.0,
        ),
    )


def _parse_lighting(raw: Mapping[str, Any] | None) -> _LightingParams:
    cfg = _require_mapping(raw, "lighting") if raw is not None else {}
    start_hour = _require_float(
        cfg.get("photoperiod_start_hour", _DEFAULT_PHOTOPERIOD_START_HOUR),
        "lighting.photoperiod_start_hour",
        min_value=0.0,
        max_value=_HOURS_PER_DAY,
    )
    end_hour = _require_float(
        cfg.get("photoperiod_end_hour", _DEFAULT_PHOTOPERIOD_END_HOUR),
        "lighting.photoperiod_end_hour",
        min_value=0.0,
        max_value=_HOURS_PER_DAY,
    )
    if start_hour == end_hour:
        raise ValueError(
            "lighting.photoperiod_start_hour and lighting.photoperiod_end_hour "
            "must differ (use 0.0 and 24.0 for a 24h photoperiod)"
        )
    if start_hour == _HOURS_PER_DAY:
        raise ValueError("lighting.photoperiod_start_hour must be < 24.0")
    return _LightingParams(
        led_max_kw=_require_float(
            cfg.get("led_max_kw", _DEFAULT_LED_MAX_KW),
            "lighting.led_max_kw",
            min_value=0.0,
        ),
        led_ppe_umol_per_j=_require_float(
            cfg.get("led_ppe_umol_per_j", _DEFAULT_LED_PPE_UMOL_PER_J),
            "lighting.led_ppe_umol_per_j",
            min_value=0.0,
            strict_min=True,
        ),
        led_heat_fraction=_require_float(
            cfg.get("led_heat_fraction", _DEFAULT_LED_HEAT_FRACTION),
            "lighting.led_heat_fraction",
            min_value=0.0,
            max_value=1.0,
        ),
        par_fraction=_require_float(
            cfg.get("par_fraction", _DEFAULT_PAR_FRACTION),
            "lighting.par_fraction",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        ),
        solar_ppfd_per_w=_require_float(
            cfg.get("solar_ppfd_per_w", _DEFAULT_SOLAR_PPFD_PER_W),
            "lighting.solar_ppfd_per_w",
            min_value=0.0,
            strict_min=True,
        ),
        dli_target_mol_m2_day=_require_float(
            cfg.get("dli_target_mol_m2_day", _DEFAULT_DLI_TARGET_MOL_M2_DAY),
            "lighting.dli_target_mol_m2_day",
            min_value=0.0,
        ),
        photoperiod_start_hour=start_hour,
        photoperiod_end_hour=end_hour,
    )


def _parse_chp(raw: Mapping[str, Any] | None) -> _ChpParams:
    cfg = _require_mapping(raw, "chp") if raw is not None else {}
    eta_elec = _require_float(
        cfg.get("eta_elec", _DEFAULT_CHP_ETA_ELEC),
        "chp.eta_elec",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    eta_th = _require_float(
        cfg.get("eta_th", _DEFAULT_CHP_ETA_TH),
        "chp.eta_th",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )
    if eta_elec + eta_th > 1.0 + 1e-12:
        raise ValueError(
            f"chp.eta_elec + chp.eta_th must be <= 1.0 (got {eta_elec + eta_th:.6f})"
        )
    return _ChpParams(
        p_elec_max_kw=_require_float(
            cfg.get("p_elec_max_kw", 0.0),
            "chp.p_elec_max_kw",
            min_value=0.0,
        ),
        eta_elec=eta_elec,
        eta_th=eta_th,
        gas_co2_kg_per_kwh_fuel=_require_float(
            cfg.get("gas_co2_kg_per_kwh_fuel", _DEFAULT_GAS_CO2_KG_PER_KWH_FUEL),
            "chp.gas_co2_kg_per_kwh_fuel",
            min_value=0.0,
        ),
        flue_co2_capture_eff=_require_float(
            cfg.get("flue_co2_capture_eff", _DEFAULT_CHP_FLUE_CO2_CAPTURE_EFF),
            "chp.flue_co2_capture_eff",
            min_value=0.0,
            max_value=1.0,
        ),
        om_eur_per_kwh_e=_require_float(
            cfg.get("om_eur_per_kwh_e", _DEFAULT_CHP_OM_EUR_PER_KWH_E),
            "chp.om_eur_per_kwh_e",
            min_value=0.0,
        ),
    )


def _parse_buffer(raw: Mapping[str, Any] | None) -> _BufferParams:
    cfg = _require_mapping(raw, "thermal_buffer") if raw is not None else {}
    capacity = _require_float(
        cfg.get("capacity_kwh_th", 0.0),
        "thermal_buffer.capacity_kwh_th",
        min_value=0.0,
    )
    default_power = capacity if capacity > 0.0 else 0.0
    max_charge = _require_float(
        cfg.get("max_charge_kw_th", default_power),
        "thermal_buffer.max_charge_kw_th",
        min_value=0.0,
    )
    max_discharge = _require_float(
        cfg.get("max_discharge_kw_th", default_power),
        "thermal_buffer.max_discharge_kw_th",
        min_value=0.0,
    )
    standby_loss = _require_float(
        cfg.get("standby_loss_per_hour", _DEFAULT_BUFFER_STANDBY_LOSS_PER_HOUR),
        "thermal_buffer.standby_loss_per_hour",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    soc_min = _require_float(
        cfg.get("soc_min", _DEFAULT_BUFFER_SOC_MIN),
        "thermal_buffer.soc_min",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_float(
        cfg.get("soc_max", _DEFAULT_BUFFER_SOC_MAX),
        "thermal_buffer.soc_max",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_min > soc_max:
        raise ValueError(
            f"thermal_buffer.soc_min ({soc_min}) must be <= soc_max ({soc_max})"
        )
    default_init = min(max(_DEFAULT_BUFFER_SOC_INIT, soc_min), soc_max)
    soc_init = _require_float(
        cfg.get("soc_init", default_init),
        "thermal_buffer.soc_init",
        min_value=0.0,
        max_value=1.0,
    )
    if soc_init < soc_min or soc_init > soc_max:
        raise ValueError(
            f"thermal_buffer.soc_init ({soc_init}) must lie within "
            f"[soc_min={soc_min}, soc_max={soc_max}]"
        )
    return _BufferParams(
        capacity_kwh_th=capacity,
        max_charge_kw_th=max_charge,
        max_discharge_kw_th=max_discharge,
        standby_loss_per_hour=standby_loss,
        soc_min=soc_min,
        soc_max=soc_max,
        soc_init=soc_init,
    )


def _parse_heat_pump(raw: Mapping[str, Any] | None) -> _HeatPumpParams:
    cfg = _require_mapping(raw, "heat_pump") if raw is not None else {}
    max_th_kw = _require_float(
        cfg.get("max_th_kw", 0.0),
        "heat_pump.max_th_kw",
        min_value=0.0,
    )
    cop_nominal = _require_float(
        cfg.get("cop_nominal", _DEFAULT_HP_COP_NOMINAL),
        "heat_pump.cop_nominal",
        min_value=0.0,
        strict_min=True,
    )
    use_ambient_cop = _require_bool(
        cfg.get("use_ambient_cop", False),
        "heat_pump.use_ambient_cop",
    )
    cop_min = _require_float(
        cfg.get("cop_min", _DEFAULT_HP_COP_MIN),
        "heat_pump.cop_min",
        min_value=0.0,
        strict_min=True,
    )
    cop_max = _require_float(
        cfg.get("cop_max", _DEFAULT_HP_COP_MAX),
        "heat_pump.cop_max",
        min_value=0.0,
        strict_min=True,
    )
    if cop_min > cop_max:
        raise ValueError(
            f"heat_pump.cop_min ({cop_min}) must be <= cop_max ({cop_max})"
        )
    ref_outdoor = _require_float(
        cfg.get("ref_outdoor_temp_c", _DEFAULT_HP_REF_OUTDOOR_TEMP_C),
        "heat_pump.ref_outdoor_temp_c",
    )
    supply_temp = _require_float(
        cfg.get("supply_temp_c", _DEFAULT_HP_SUPPLY_TEMP_C),
        "heat_pump.supply_temp_c",
    )
    if supply_temp <= ref_outdoor:
        raise ValueError(
            f"heat_pump.supply_temp_c ({supply_temp}) must be > "
            f"ref_outdoor_temp_c ({ref_outdoor})"
        )
    return _HeatPumpParams(
        max_th_kw=max_th_kw,
        cop_nominal=cop_nominal,
        use_ambient_cop=use_ambient_cop,
        cop_min=cop_min,
        cop_max=cop_max,
        ref_outdoor_temp_c=ref_outdoor,
        supply_temp_c=supply_temp,
    )


def _parse_boiler(raw: Mapping[str, Any] | None) -> _BoilerParams:
    cfg = _require_mapping(raw, "aux_boiler") if raw is not None else {}
    eta_boiler = _require_float(
        cfg.get("eta_boiler", _DEFAULT_BOILER_ETA),
        "aux_boiler.eta_boiler",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    max_th_raw = cfg.get("max_th_kw")
    max_th_kw: float | None = None
    if max_th_raw is not None:
        max_th_kw = _require_float(
            max_th_raw,
            "aux_boiler.max_th_kw",
            min_value=0.0,
        )
    gas_co2 = _require_float(
        cfg.get("gas_co2_kg_per_kwh_fuel", _DEFAULT_GAS_CO2_KG_PER_KWH_FUEL),
        "aux_boiler.gas_co2_kg_per_kwh_fuel",
        min_value=0.0,
    )
    return _BoilerParams(
        eta_boiler=eta_boiler,
        max_th_kw=max_th_kw,
        gas_co2_kg_per_kwh_fuel=gas_co2,
    )


def _parse_co2(raw: Mapping[str, Any] | None) -> _Co2Params:
    cfg = _require_mapping(raw, "co2") if raw is not None else {}
    pure_price = _require_float(
        cfg.get("pure_co2_eur_per_kg", _DEFAULT_PURE_CO2_EUR_PER_KG),
        "co2.pure_co2_eur_per_kg",
        min_value=0.0,
    )
    max_pure_raw = cfg.get("max_pure_co2_kg_per_hour")
    max_pure: float | None = None
    if max_pure_raw is not None:
        max_pure = _require_float(
            max_pure_raw,
            "co2.max_pure_co2_kg_per_hour",
            min_value=0.0,
        )
    return _Co2Params(
        pure_co2_eur_per_kg=pure_price,
        max_pure_co2_kg_per_hour=max_pure,
    )


# ---------------------------------------------------------------------------
# Public Component 1: Heat Pump COP
# ---------------------------------------------------------------------------
def compute_heat_pump_cop(
    outdoor_temp_c: float,
    *,
    cop_nominal: float = _DEFAULT_HP_COP_NOMINAL,
    use_ambient_cop: bool = True,
    cop_min: float = _DEFAULT_HP_COP_MIN,
    cop_max: float = _DEFAULT_HP_COP_MAX,
    ref_outdoor_temp_c: float = _DEFAULT_HP_REF_OUTDOOR_TEMP_C,
    supply_temp_c: float = _DEFAULT_HP_SUPPLY_TEMP_C,
) -> float:
    """Compute electric heat pump COP (fixed or ambient Carnot-scaled).

    Args:
        outdoor_temp_c: Outdoor ambient dry-bulb temperature (°C).
        cop_nominal: Rated COP at ``ref_outdoor_temp_c`` (dimensionless, > 0).
        use_ambient_cop: If False, returns ``cop_nominal`` directly.
        cop_min: Lower COP bound when ``use_ambient_cop`` is True (> 0).
        cop_max: Upper COP bound when ``use_ambient_cop`` is True (>= cop_min).
        ref_outdoor_temp_c: Reference outdoor rating temperature (°C).
        supply_temp_c: Heating water supply temperature (°C, > ref_outdoor_temp_c).

    Returns:
        Effective COP (dimensionless).
    """
    t_out = _require_float(outdoor_temp_c, "outdoor_temp_c")
    nom = _require_float(cop_nominal, "cop_nominal", min_value=0.0, strict_min=True)
    ambient = _require_bool(use_ambient_cop, "use_ambient_cop")
    if not ambient:
        return nom
    c_min = _require_float(cop_min, "cop_min", min_value=0.0, strict_min=True)
    c_max = _require_float(cop_max, "cop_max", min_value=0.0, strict_min=True)
    if c_min > c_max:
        raise ValueError(f"cop_min ({c_min}) must be <= cop_max ({c_max})")
    t_ref = _require_float(ref_outdoor_temp_c, "ref_outdoor_temp_c")
    t_sup = _require_float(supply_temp_c, "supply_temp_c")
    if t_sup <= t_ref:
        raise ValueError(
            f"supply_temp_c ({t_sup}) must be > ref_outdoor_temp_c ({t_ref})"
        )
    # Carnot-scaled ratio anchored at (t_ref, t_sup) so COP(t_ref) == nom
    ref_lift = max(
        _MIN_CARNOT_DELTA_K, (t_sup + _KELVIN_OFFSET) - (t_ref + _KELVIN_OFFSET)
    )
    actual_lift = max(
        _MIN_CARNOT_DELTA_K, (t_sup + _KELVIN_OFFSET) - (t_out + _KELVIN_OFFSET)
    )
    cop_raw = nom * (ref_lift / actual_lift)
    return min(c_max, max(c_min, cop_raw))


# ---------------------------------------------------------------------------
# Public Component 2: Greenhouse Thermal Envelope Demand
# ---------------------------------------------------------------------------
def _compute_thermal_arrays(
    outdoor_temp_c: list[float],
    solar_irradiance_w_m2: list[float],
    indoor_temp_setpoint_c: list[float],
    led_kw: list[float],
    led_heat_fraction: float,
    gh: _GreenhouseParams,
    explicit_screen: list[bool] | None,
) -> tuple[list[bool], list[float], list[float], list[float], list[float]]:
    n_steps = len(outdoor_temp_c)
    cover_area_m2 = gh.floor_area_m2 * gh.cover_area_ratio
    vent_coeff_kw_per_k = (
        gh.air_changes_per_hour
        * gh.floor_area_m2
        * gh.average_height_m
        * gh.air_density_kg_m3
        * gh.air_specific_heat_kj_kgk
    ) / _SECONDS_PER_HOUR
    solar_gain_factor_kw_per_wm2 = (
        gh.solar_transmittance * gh.floor_area_m2 * gh.solar_heat_fraction
    ) / 1000.0

    screen_list: list[bool] = []
    u_eff_list: list[float] = []
    gross_list: list[float] = []
    led_gain_list: list[float] = []
    net_list: list[float] = []

    for t in range(n_steps):
        irr = solar_irradiance_w_m2[t]
        deployed = (
            explicit_screen[t]
            if explicit_screen is not None
            else (irr <= gh.screen_irradiance_threshold_w_m2)
        )
        u_eff = (
            gh.cover_u_value_w_m2k * (1.0 - gh.screen_u_reduction)
            if deployed
            else gh.cover_u_value_w_m2k
        )
        delta_t = indoor_temp_setpoint_c[t] - outdoor_temp_c[t]
        env_loss_kw = (u_eff * cover_area_m2 * delta_t) / 1000.0
        vent_loss_kw = vent_coeff_kw_per_k * delta_t
        solar_gain_kw = irr * solar_gain_factor_kw_per_wm2
        gross_raw = env_loss_kw + vent_loss_kw - solar_gain_kw
        gross_kw = gross_raw if gross_raw > _EPS else 0.0
        led_gain_raw = led_kw[t] * led_heat_fraction
        led_gain_kw = led_gain_raw if led_gain_raw > _EPS else 0.0
        net_raw = gross_kw - led_gain_kw
        net_kw = net_raw if net_raw > _EPS else 0.0

        screen_list.append(deployed)
        u_eff_list.append(u_eff)
        gross_list.append(gross_kw)
        led_gain_list.append(led_gain_kw)
        net_list.append(net_kw)

    return screen_list, u_eff_list, gross_list, led_gain_list, net_list


def compute_greenhouse_thermal_demand(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute per-step greenhouse heating demand from weather, screen, and LED gain.

    Args:
        payload: Dict containing ``outdoor_temp_c`` (°C), ``solar_irradiance_w_m2``
            (W/m²), and optional ``step_hours``, ``indoor_temp_setpoint_c`` (°C),
            ``led_kw`` (kW_e), ``led_heat_fraction``, ``screen_deployed``, and
            ``greenhouse`` parameter dict.

    Returns:
        Dict with per-step thermal series (``screen_deployed``,
        ``effective_u_value_w_m2k``, ``gross_heat_demand_kw``,
        ``led_heat_gain_kw``, ``heat_demand_kw``) and totals (``total_gross_heat_kwh``,
        ``total_led_heat_gain_kwh``, ``total_heat_demand_kwh``,
        ``peak_heat_demand_kw``).
    """
    data = _require_mapping(payload, "payload")
    step_hours, _ = _validate_step_hours(data.get("step_hours", 1.0))
    outdoor = _require_series(data.get("outdoor_temp_c"), "outdoor_temp_c")
    n_steps = len(outdoor)
    solar = _require_series(
        data.get("solar_irradiance_w_m2"),
        "solar_irradiance_w_m2",
        expected_len=n_steps,
        min_value=0.0,
    )
    setpoint = _resolve_scalar_or_series(
        data.get("indoor_temp_setpoint_c", _DEFAULT_INDOOR_TEMP_SETPOINT_C),
        "indoor_temp_setpoint_c",
        n_steps,
    )
    led_kw = _resolve_scalar_or_series(
        data.get("led_kw", 0.0),
        "led_kw",
        n_steps,
        min_value=0.0,
    )
    led_heat_fraction = _require_float(
        data.get("led_heat_fraction", _DEFAULT_LED_HEAT_FRACTION),
        "led_heat_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    gh = _parse_greenhouse(data.get("greenhouse"))

    explicit_screen: list[bool] | None = None
    if data.get("screen_deployed") is not None:
        raw_scr = data["screen_deployed"]
        if isinstance(raw_scr, (str, bytes, Mapping)) or not isinstance(
            raw_scr, Sequence
        ):
            raise ValueError("screen_deployed must be a sequence of booleans")
        if len(raw_scr) != n_steps:
            raise ValueError(
                f"screen_deployed length ({len(raw_scr)}) does not match horizon ({n_steps})"
            )
        explicit_screen = [
            _require_bool(v, f"screen_deployed[{i}]") for i, v in enumerate(raw_scr)
        ]

    screen, u_eff, gross, led_gain, net = _compute_thermal_arrays(
        outdoor,
        solar,
        setpoint,
        led_kw,
        led_heat_fraction,
        gh,
        explicit_screen,
    )
    return {
        "step_hours": step_hours,
        "screen_deployed": screen,
        "effective_u_value_w_m2k": u_eff,
        "gross_heat_demand_kw": gross,
        "led_heat_gain_kw": led_gain,
        "heat_demand_kw": net,
        "total_gross_heat_kwh": math.fsum(q * step_hours for q in gross),
        "total_led_heat_gain_kwh": math.fsum(q * step_hours for q in led_gain),
        "total_heat_demand_kwh": math.fsum(q * step_hours for q in net),
        "peak_heat_demand_kw": max(net, default=0.0),
    }


# ---------------------------------------------------------------------------
# Public Component 3: Agronomic PAR / DLI & Price-Responsive LED Flexibility
# ---------------------------------------------------------------------------
def _compute_lighting_core(
    solar_irradiance_w_m2: list[float],
    elec_price_eur_per_kwh: list[float],
    step_hours: float,
    steps_per_day: int,
    start_hour_of_day: float,
    gh: _GreenhouseParams,
    lighting: _LightingParams,
) -> dict[str, Any]:
    n_steps = len(solar_irradiance_w_m2)
    solar_ppfd = [
        irr * lighting.par_fraction * gh.solar_transmittance * lighting.solar_ppfd_per_w
        for irr in solar_irradiance_w_m2
    ]
    ppfd_per_kw_led = (1000.0 * lighting.led_ppe_umol_per_j) / gh.floor_area_m2
    # 1 kWh_e of LED delivers (3.6 * PPE / floor_area_m2) mol/(m²·day)
    dli_per_kwh_led = (3.6 * lighting.led_ppe_umol_per_j) / gh.floor_area_m2
    ppfd_to_dli_step = (step_hours * _SECONDS_PER_HOUR) / 1e6

    baseline_led_kw = [0.0] * n_steps
    flexible_led_kw = [0.0] * n_steps
    daily_solar_dli: list[float] = []
    daily_base_dli: list[float] = []
    daily_flex_dli: list[float] = []

    photoperiod_mask = [
        _is_in_photoperiod(
            start_hour_of_day + t * step_hours,
            lighting.photoperiod_start_hour,
            lighting.photoperiod_end_hour,
        )
        for t in range(n_steps)
    ]

    for day_start in range(0, n_steps, steps_per_day):
        day_end = min(n_steps, day_start + steps_per_day)
        solar_dli = math.fsum(
            solar_ppfd[t] * ppfd_to_dli_step for t in range(day_start, day_end)
        )
        daily_solar_dli.append(solar_dli)

        dli_deficit = max(0.0, lighting.dli_target_mol_m2_day - solar_dli)
        window_steps = [t for t in range(day_start, day_end) if photoperiod_mask[t]]

        if dli_deficit > _EPS and window_steps and lighting.led_max_kw > 0.0:
            req_kwh = dli_deficit / dli_per_kwh_led
            max_day_kwh = len(window_steps) * lighting.led_max_kw * step_hours
            alloc_kwh = min(req_kwh, max_day_kwh)

            # Baseline: uniform allocation across photoperiod steps
            uniform_kw = min(
                lighting.led_max_kw,
                alloc_kwh / (len(window_steps) * step_hours),
            )
            for t in window_steps:
                baseline_led_kw[t] = _snap_nonneg(uniform_kw)

            # Flexible: lowest-electricity-price photoperiod steps first
            sorted_steps = sorted(
                window_steps, key=lambda idx: (elec_price_eur_per_kwh[idx], idx)
            )
            rem_kwh = alloc_kwh
            step_cap_kwh = lighting.led_max_kw * step_hours
            for t in sorted_steps:
                if rem_kwh <= _EPS:
                    break
                take_kwh = min(step_cap_kwh, rem_kwh)
                flexible_led_kw[t] = _snap_nonneg(take_kwh / step_hours)
                rem_kwh -= take_kwh

        base_dli = math.fsum(
            (solar_ppfd[t] + baseline_led_kw[t] * ppfd_per_kw_led) * ppfd_to_dli_step
            for t in range(day_start, day_end)
        )
        flex_dli = math.fsum(
            (solar_ppfd[t] + flexible_led_kw[t] * ppfd_per_kw_led) * ppfd_to_dli_step
            for t in range(day_start, day_end)
        )
        daily_base_dli.append(base_dli)
        daily_flex_dli.append(flex_dli)

    base_total_ppfd = [
        solar_ppfd[t] + baseline_led_kw[t] * ppfd_per_kw_led for t in range(n_steps)
    ]
    flex_total_ppfd = [
        solar_ppfd[t] + flexible_led_kw[t] * ppfd_per_kw_led for t in range(n_steps)
    ]

    return _summarize_lighting(
        solar_ppfd=solar_ppfd,
        baseline_led_kw=baseline_led_kw,
        flexible_led_kw=flexible_led_kw,
        base_total_ppfd=base_total_ppfd,
        flex_total_ppfd=flex_total_ppfd,
        daily_solar_dli=daily_solar_dli,
        daily_base_dli=daily_base_dli,
        daily_flex_dli=daily_flex_dli,
        elec_price_eur_per_kwh=elec_price_eur_per_kwh,
        step_hours=step_hours,
        dli_target=lighting.dli_target_mol_m2_day,
    )


def _summarize_lighting(
    *,
    solar_ppfd: list[float],
    baseline_led_kw: list[float],
    flexible_led_kw: list[float],
    base_total_ppfd: list[float],
    flex_total_ppfd: list[float],
    daily_solar_dli: list[float],
    daily_base_dli: list[float],
    daily_flex_dli: list[float],
    elec_price_eur_per_kwh: list[float],
    step_hours: float,
    dli_target: float,
) -> dict[str, Any]:
    n_days = len(daily_solar_dli)
    dli_tol = max(1e-9, 1e-9 * dli_target)
    base_sat_count = 0
    for d in daily_base_dli:
        if d + dli_tol >= dli_target:
            base_sat_count += 1
    flex_sat_count = 0
    for d in daily_flex_dli:
        if d + dli_tol >= dli_target:
            flex_sat_count += 1
    base_sat = base_sat_count / n_days if n_days > 0 else 1.0
    flex_sat = flex_sat_count / n_days if n_days > 0 else 1.0
    base_kwh = math.fsum(p * step_hours for p in baseline_led_kw)
    flex_kwh = math.fsum(p * step_hours for p in flexible_led_kw)
    base_cost = math.fsum(
        baseline_led_kw[t] * step_hours * elec_price_eur_per_kwh[t]
        for t in range(len(baseline_led_kw))
    )
    flex_cost = math.fsum(
        flexible_led_kw[t] * step_hours * elec_price_eur_per_kwh[t]
        for t in range(len(flexible_led_kw))
    )
    savings = _snap_zero(base_cost - flex_cost)
    return {
        "solar_ppfd_umol_m2s": solar_ppfd,
        "baseline_led_kw": baseline_led_kw,
        "flexible_led_kw": flexible_led_kw,
        "baseline_total_ppfd_umol_m2s": base_total_ppfd,
        "flexible_total_ppfd_umol_m2s": flex_total_ppfd,
        "daily_solar_dli_mol_m2_day": daily_solar_dli,
        "daily_baseline_dli_mol_m2_day": daily_base_dli,
        "daily_flexible_dli_mol_m2_day": daily_flex_dli,
        "dli_target_mol_m2_day": dli_target,
        "baseline_dli_satisfaction_rate": base_sat,
        "flexible_dli_satisfaction_rate": flex_sat,
        "baseline_lighting_elec_kwh": base_kwh,
        "flexible_lighting_elec_kwh": flex_kwh,
        "baseline_lighting_cost_eur": base_cost,
        "flexible_lighting_cost_eur": flex_cost,
        "lighting_cost_savings_eur": savings,
    }


def compute_par_dli_schedule(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute canopy PAR/PPFD, daily DLI, and price-responsive LED schedule.

    Allocates supplemental LED power to the lowest-electricity-price steps
    within each day's allowed photoperiod up to ``led_max_kw`` to satisfy
    ``dli_target_mol_m2_day`` (or max achievable), compared against a fixed
    uniform baseline across the same photoperiod.

    Args:
        payload: Dict with ``solar_irradiance_w_m2`` (W/m²),
            ``elec_price_eur_per_kwh`` (€/kWh_e), and optional ``step_hours``,
            ``start_hour_of_day``, ``greenhouse``, and ``lighting`` dicts.

    Returns:
        Dict with solar/total PPFD, baseline & flexible LED schedules, daily
        DLI series, DLI satisfaction rates, and lighting cost savings.
    """
    data = _require_mapping(payload, "payload")
    step_hours, steps_per_day = _validate_step_hours(data.get("step_hours", 1.0))
    start_hour = _require_float(
        data.get("start_hour_of_day", 0.0),
        "start_hour_of_day",
        min_value=0.0,
        max_value=_HOURS_PER_DAY,
        strict_max=True,
    )
    solar = _require_series(
        data.get("solar_irradiance_w_m2"), "solar_irradiance_w_m2", min_value=0.0
    )
    n_steps = len(solar)
    elec_price = _require_series(
        data.get("elec_price_eur_per_kwh"),
        "elec_price_eur_per_kwh",
        expected_len=n_steps,
    )
    gh = _parse_greenhouse(data.get("greenhouse"))
    lighting = _parse_lighting(data.get("lighting"))
    return _compute_lighting_core(
        solar_irradiance_w_m2=solar,
        elec_price_eur_per_kwh=elec_price,
        step_hours=step_hours,
        steps_per_day=steps_per_day,
        start_hour_of_day=start_hour,
        gh=gh,
        lighting=lighting,
    )


# ---------------------------------------------------------------------------
# Internal Multi-Carrier Hub Dispatch Engine
# ---------------------------------------------------------------------------
def _chp_next_segment(
    *,
    chp_e: float,
    chp: _ChpParams,
    elec_load_total_kw: float,
    co2_demand_kg: float,
    max_pure_co2_kg_step: float | None,
    step_hours: float,
    p_imp: float,
    p_exp: float,
    p_gas: float,
    p_co2: float,
) -> tuple[float, float]:
    """Return ``(segment_cap_kw_e, net_cost_eur_per_kwh_e_before_heat)``.

    Evaluates the next linear segment of CHP electrical output starting at
    ``chp_e``, respecting the self-consumption/export breakpoint and CO2
    dosing displacement breakpoints.
    """
    rem_e = chp.p_elec_max_kw - chp_e
    if rem_e <= _EPS:
        return 0.0, math.inf

    c_gross = (p_gas / chp.eta_elec) + chp.om_eur_per_kwh_e

    # Electricity value breakpoint: self-consumption (p_imp) vs export (p_exp)
    if chp_e + _EPS < elec_load_total_kw:
        v_elec = p_imp
        elec_seg = elec_load_total_kw - chp_e
    else:
        v_elec = p_exp
        elec_seg = rem_e

    # CO2 displacement breakpoint
    r_co2 = chp.co2_kg_per_kwh_e
    v_co2 = 0.0
    co2_seg = rem_e
    if r_co2 > _EPS and co2_demand_kg > _EPS and p_co2 > 0.0:
        co2_rate_per_kw = r_co2 * step_hours
        co2_so_far = chp_e * co2_rate_per_kw
        if max_pure_co2_kg_step is None or max_pure_co2_kg_step >= co2_demand_kg:
            # Pure CO2 uncapped: every kg up to co2_demand_kg displaces purchase
            if co2_so_far + _EPS < co2_demand_kg:
                v_co2 = r_co2 * p_co2
                co2_seg = (co2_demand_kg - co2_so_far) / co2_rate_per_kw
        else:
            # Capped pure CO2: first (demand - cap) eliminates shortfall (0 EUR),
            # remaining [demand - cap, demand] displaces purchased pure CO2.
            shortfall_zone_kg = co2_demand_kg - max_pure_co2_kg_step
            if co2_so_far + _EPS < shortfall_zone_kg:
                v_co2 = 0.0
                co2_seg = (shortfall_zone_kg - co2_so_far) / co2_rate_per_kw
            elif co2_so_far + _EPS < co2_demand_kg:
                v_co2 = r_co2 * p_co2
                co2_seg = (co2_demand_kg - co2_so_far) / co2_rate_per_kw

    seg_cap = min(rem_e, elec_seg, co2_seg)
    net_cost_e = c_gross - v_elec - v_co2
    return seg_cap, net_cost_e


def _chp_co2_credit_for_self_powered_hp(
    *,
    chp_e: float,
    chp: _ChpParams,
    co2_demand_kg: float,
    max_pure_co2_kg_step: float | None,
    step_hours: float,
    p_co2: float,
) -> tuple[float, float]:
    """Return ``(co2_seg_kw_e, co2_value_eur_per_kwh_e)`` for CHP+HP coupled mode."""
    rem_e = chp.p_elec_max_kw - chp_e
    if rem_e <= _EPS:
        return 0.0, 0.0
    r_co2 = chp.co2_kg_per_kwh_e
    if r_co2 <= _EPS or co2_demand_kg <= _EPS or p_co2 <= 0.0:
        return rem_e, 0.0
    co2_rate_per_kw = r_co2 * step_hours
    co2_so_far = chp_e * co2_rate_per_kw
    if max_pure_co2_kg_step is None or max_pure_co2_kg_step >= co2_demand_kg:
        if co2_so_far + _EPS < co2_demand_kg:
            return min(rem_e, (co2_demand_kg - co2_so_far) / co2_rate_per_kw), (
                r_co2 * p_co2
            )
        return rem_e, 0.0
    shortfall_zone_kg = co2_demand_kg - max_pure_co2_kg_step
    if co2_so_far + _EPS < shortfall_zone_kg:
        return min(rem_e, (shortfall_zone_kg - co2_so_far) / co2_rate_per_kw), 0.0
    if co2_so_far + _EPS < co2_demand_kg:
        return min(rem_e, (co2_demand_kg - co2_so_far) / co2_rate_per_kw), (
            r_co2 * p_co2
        )
    return rem_e, 0.0


def _estimate_future_profitable_demand_kwh(
    *,
    t_now: int,
    threshold_cost: float,
    sparse_events: list[tuple[int, float, float]],
    first_event_after: list[int],
    gamma_pows: list[float],
    v_best_after: list[float],
    max_lookahead_steps: int,
    cap_kwh: float,
) -> float:
    """Estimate future displaceable heat (in current-step kWh_th) worth > threshold.

    Scans forward over sparse non-empty displaceable heat events after ``t_now``
    accounting for exponential standby decay ``gamma**(tau - t_now)`` and returns
    the maximum energy needed at ``t_now`` to serve strictly higher-value future
    heat blocks (early-exits once ``cap_kwh`` is reached, the lookahead window
    ends, or discounted max future value falls to threshold).
    """
    if cap_kwh <= _EPS or v_best_after[t_now] <= threshold_cost + _EPS:
        return 0.0

    start_idx = first_event_after[t_now]
    n_events = len(sparse_events)
    if start_idx >= n_events:
        return 0.0

    needed_now = 0.0
    end_t = t_now + max_lookahead_steps
    thresh = threshold_cost + _EPS
    for idx in range(start_idx, n_events):
        tau, blk_kwh, blk_cost = sparse_events[idx]
        if tau > end_t:
            break
        decay = gamma_pows[tau - t_now]
        if decay * blk_cost > thresh:
            needed_now += blk_kwh / decay
            if needed_now >= cap_kwh:
                return cap_kwh
        elif decay * v_best_after[tau] <= thresh:
            break
    return needed_now


def _run_baseline_pass(
    *,
    screen_deployed: list[bool],
    effective_u_value_w_m2k: list[float],
    gross_heat_demand_kw: list[float],
    led_heat_gain_kw: list[float],
    heat_demand_kw: list[float],
    led_kw: list[float],
    aux_elec_kw: list[float],
    hp_cop_series: list[float],
    elec_import_price: list[float],
    gas_price: list[float],
    co2_demand_kg: list[float],
    step_hours: float,
    boiler: _BoilerParams,
    co2_cfg: _Co2Params,
) -> _HubRunResult:
    """Fast exact baseline pass (fixed LED, boiler-only heat, pure CO2, no buffer)."""
    n_steps = len(heat_demand_kw)
    zeros = [0.0] * n_steps
    inv_eta_boiler = step_hours / boiler.eta_boiler
    p_co2 = co2_cfg.pure_co2_eur_per_kg
    max_pure_co2_step: float | None = (
        co2_cfg.max_pure_co2_kg_per_hour * step_hours
        if co2_cfg.max_pure_co2_kg_per_hour is not None
        else None
    )

    grid_imp_list: list[float] = []
    co2_purch_list: list[float] = []
    co2_short_list: list[float] = []
    step_cost_list: list[float] = []

    for t in range(n_steps):
        q_th = heat_demand_kw[t]
        grid_imp = led_kw[t] + aux_elec_kw[t]
        if grid_imp <= _EPS:
            grid_imp = 0.0
        m_co2 = co2_demand_kg[t]
        if max_pure_co2_step is not None and m_co2 > max_pure_co2_step:
            co2_purch = max_pure_co2_step
            co2_short = m_co2 - max_pure_co2_step
        else:
            co2_purch = m_co2
            co2_short = 0.0
        step_cost = (
            grid_imp * step_hours * elec_import_price[t]
            + q_th * inv_eta_boiler * gas_price[t]
            + co2_purch * p_co2
        )
        grid_imp_list.append(grid_imp)
        co2_purch_list.append(co2_purch)
        co2_short_list.append(co2_short)
        step_cost_list.append(step_cost)

    return _HubRunResult(
        screen_deployed=screen_deployed,
        effective_u_value_w_m2k=effective_u_value_w_m2k,
        gross_heat_demand_kw=gross_heat_demand_kw,
        led_heat_gain_kw=led_heat_gain_kw,
        heat_demand_kw=heat_demand_kw,
        led_kw=led_kw,
        aux_elec_kw=aux_elec_kw,
        hp_cop=hp_cop_series,
        hp_elec_kw=list(zeros),
        hp_th_kw=list(zeros),
        chp_elec_kw=list(zeros),
        chp_th_kw=list(zeros),
        chp_fuel_kwh=list(zeros),
        aux_boiler_th_kw=list(heat_demand_kw),
        buffer_charge_kw=list(zeros),
        buffer_discharge_kw=list(zeros),
        buffer_standby_loss_kwh=list(zeros),
        buffer_energy_kwh=list(zeros),
        buffer_soc=list(zeros),
        heat_dumped_kw=list(zeros),
        grid_import_kw=grid_imp_list,
        grid_export_kw=list(zeros),
        co2_demand_kg=co2_demand_kg,
        co2_from_chp_kg=list(zeros),
        co2_purchased_kg=co2_purch_list,
        co2_shortfall_kg=co2_short_list,
        step_net_cost_eur=step_cost_list,
        displaceable_blocks=[],
        buffer_energy_init_kwh=0.0,
        buffer_energy_end_kwh=0.0,
        net_cost_eur=math.fsum(step_cost_list),
    )


def _run_hub_pass(
    *,
    screen_deployed: list[bool],
    effective_u_value_w_m2k: list[float],
    gross_heat_demand_kw: list[float],
    led_heat_gain_kw: list[float],
    heat_demand_kw: list[float],
    led_kw: list[float],
    aux_elec_kw: list[float],
    hp_cop_series: list[float],
    elec_import_price: list[float],
    elec_export_price: list[float],
    gas_price: list[float],
    co2_demand_kg: list[float],
    step_hours: float,
    chp: _ChpParams,
    buf: _BufferParams,
    hp: _HeatPumpParams,
    boiler: _BoilerParams,
    co2_cfg: _Co2Params,
    use_buffer: bool,
    ref_displaceable_blocks: list[list[tuple[float, float]]] | None = None,
) -> _HubRunResult:
    """Execute one deterministic forward pass of the multi-carrier hub."""
    n_steps = len(heat_demand_kw)
    r_th = chp.heat_to_power_ratio
    max_pure_co2_step: float | None = (
        co2_cfg.max_pure_co2_kg_per_hour * step_hours
        if co2_cfg.max_pure_co2_kg_per_hour is not None
        else None
    )

    buffer_active = use_buffer and buf.capacity_kwh_th > 0.0
    gamma = (1.0 - buf.standby_loss_per_hour) ** step_hours
    decay_factor = 1.0 - gamma
    e_min = buf.capacity_kwh_th * buf.soc_min if buffer_active else 0.0
    e_max = buf.capacity_kwh_th * buf.soc_max if buffer_active else 0.0
    e_init = buf.capacity_kwh_th * buf.soc_init if buffer_active else 0.0

    max_lookahead_steps = min(
        max(1, n_steps - 1), max(1, round(_MAX_LOOKAHEAD_HOURS / step_hours))
    )

    # Precompute backward discounted max marginal heat value, sparse displaceable
    # event index, and gamma powers once in O(N) for fast lookahead queries.
    v_best_after = [0.0] * n_steps
    sparse_events: list[tuple[int, float, float]] = []
    first_event_after = [0] * n_steps
    gamma_pows: list[float] = []
    if buffer_active and ref_displaceable_blocks is not None and n_steps > 1:
        for t in range(n_steps - 2, -1, -1):
            next_blocks = ref_displaceable_blocks[t + 1]
            next_top = max((cost for _, cost in next_blocks), default=0.0)
            v_best_after[t] = max(gamma * v_best_after[t + 1], gamma * next_top)
        for tau in range(n_steps):
            for blk_kwh, blk_cost in ref_displaceable_blocks[tau]:
                sparse_events.append((tau, blk_kwh, blk_cost))
            first_event_after[tau] = len(sparse_events)
        gamma_pows = [1.0] * (max_lookahead_steps + 1)
        g_acc = 1.0
        for k in range(1, max_lookahead_steps + 1):
            g_acc *= gamma
            gamma_pows[k] = g_acc

    # Neumaier compensated running buffer energy state
    e_cur = e_init
    e_comp = 0.0
    # Track total EUR cost basis of usable heat currently stored in the buffer
    buf_cost_basis_eur = 0.0

    hp_elec_list: list[float] = []
    hp_th_list: list[float] = []
    chp_elec_list: list[float] = []
    chp_th_list: list[float] = []
    chp_fuel_list: list[float] = []
    boiler_th_list: list[float] = []
    buf_chg_list: list[float] = []
    buf_dis_list: list[float] = []
    buf_loss_list: list[float] = []
    buf_energy_list: list[float] = []
    buf_soc_list: list[float] = []
    heat_dumped_list: list[float] = []
    grid_imp_list: list[float] = []
    grid_exp_list: list[float] = []
    co2_chp_list: list[float] = []
    co2_purch_list: list[float] = []
    co2_short_list: list[float] = []
    step_cost_list: list[float] = []
    displaceable_blocks_out: list[list[tuple[float, float]]] = []

    for t in range(n_steps):
        p_imp = elec_import_price[t]
        p_exp = elec_export_price[t]
        p_gas = gas_price[t]
        p_co2 = co2_cfg.pure_co2_eur_per_kg
        cop = hp_cop_series[t]
        c_boiler = p_gas / boiler.eta_boiler
        q_demand = heat_demand_kw[t]
        q_rem = q_demand
        base_elec_load = led_kw[t] + aux_elec_kw[t]
        m_co2 = co2_demand_kg[t]

        # Buffer standby decay at start of step
        e_prev = e_cur + e_comp
        if buffer_active:
            standby_loss_kwh = e_prev * decay_factor
            e_after_loss = e_prev - standby_loss_kwh
            e_avail_kwh = max(0.0, e_after_loss - e_min)
            max_dis_kw = min(buf.max_discharge_kw_th, e_avail_kwh / step_hours)
            max_chg_kw = min(
                buf.max_charge_kw_th, max(0.0, e_max - e_after_loss) / step_hours
            )
            if e_avail_kwh <= _EPS:
                buf_cost_basis_eur = 0.0
                buf_avg_cost = 0.0
            else:
                buf_avg_cost = buf_cost_basis_eur / e_avail_kwh
        else:
            standby_loss_kwh = 0.0
            e_after_loss = 0.0
            e_avail_kwh = 0.0
            max_dis_kw = 0.0
            max_chg_kw = 0.0
            buf_avg_cost = 0.0

        chp_e = 0.0
        hp_th = 0.0
        boiler_th = 0.0
        buf_dis = 0.0
        buf_chg = 0.0
        heat_dumped = 0.0
        step_blocks: list[tuple[float, float]] = []

        # ------------------------------------------------------------------
        # Stage 1A: Strictly spark-spread (+ CO2) profitable CHP (cost < 0)
        # ------------------------------------------------------------------
        if chp.p_elec_max_kw > 0.0:
            for _ in range(6):
                seg_e, net_cost_e = _chp_next_segment(
                    chp_e=chp_e,
                    chp=chp,
                    elec_load_total_kw=base_elec_load + (hp_th / cop),
                    co2_demand_kg=m_co2,
                    max_pure_co2_kg_step=max_pure_co2_step,
                    step_hours=step_hours,
                    p_imp=p_imp,
                    p_exp=p_exp,
                    p_gas=p_gas,
                    p_co2=p_co2,
                )
                if seg_e <= _EPS or net_cost_e >= -_EPS:
                    break
                chp_e += seg_e
                seg_th = seg_e * r_th
                used = min(q_rem, seg_th)
                q_rem -= used
                excess = seg_th - used
                if excess > _EPS:
                    if buffer_active and max_chg_kw > _EPS:
                        chg_add = min(max_chg_kw, excess)
                        buf_chg += chg_add
                        max_chg_kw -= chg_add
                        excess -= chg_add
                    if excess > _EPS:
                        heat_dumped += excess

        # ------------------------------------------------------------------
        # Stage 1B: Negative electricity price HP power-to-heat (cost < 0)
        # ------------------------------------------------------------------
        if hp.max_th_kw > 0.0 and p_imp < -_EPS:
            hp_rem = hp.max_th_kw - hp_th
            if hp_rem > _EPS and q_rem > _EPS:
                take = min(hp_rem, q_rem)
                hp_th += take
                q_rem -= take
                hp_rem -= take
            if buffer_active and hp_rem > _EPS and max_chg_kw > _EPS:
                chg_add = min(hp_rem, max_chg_kw)
                hp_th += chg_add
                buf_chg += chg_add
                max_chg_kw -= chg_add

        # ------------------------------------------------------------------
        # Stage 2: Serve remaining heat demand Q_rem in strict merit order
        # ------------------------------------------------------------------
        boiler_cap_kw = boiler.max_th_kw if boiler.max_th_kw is not None else math.inf
        for _ in range(16):
            if q_rem <= _EPS:
                break

            candidates: list[tuple[float, str, float]] = []

            # 1) Buffer discharge (mutually exclusive with buffer charge)
            if buffer_active and buf_chg <= _EPS and max_dis_kw > _EPS:
                # Candidate discharge cost is at least buf_avg_cost; reserve
                # energy for strictly more valuable future heat blocks.
                candidates.append((buf_avg_cost, "buffer", max_dis_kw))

            # 2) Heat pump (using CHP export first if exporting, else grid import)
            hp_rem = hp.max_th_kw - hp_th
            if hp_rem > _EPS:
                chp_surplus_e = chp_e - (base_elec_load + hp_th / cop)
                if chp_surplus_e > _EPS:
                    c_hp = p_exp / cop
                    hp_seg = min(hp_rem, chp_surplus_e * cop)
                else:
                    c_hp = p_imp / cop
                    hp_seg = hp_rem
                candidates.append((c_hp, "hp", hp_seg))

            # 3) CHP incremental heat
            if chp.p_elec_max_kw - chp_e > _EPS:
                seg_e, net_cost_e = _chp_next_segment(
                    chp_e=chp_e,
                    chp=chp,
                    elec_load_total_kw=base_elec_load + (hp_th / cop),
                    co2_demand_kg=m_co2,
                    max_pure_co2_kg_step=max_pure_co2_step,
                    step_hours=step_hours,
                    p_imp=p_imp,
                    p_exp=p_exp,
                    p_gas=p_gas,
                    p_co2=p_co2,
                )
                if seg_e > _EPS:
                    c_chp_th = net_cost_e / r_th
                    candidates.append((c_chp_th, "chp", seg_e * r_th))

            # 4) Coupled CHP directly powering HP (zero grid exchange)
            if chp.p_elec_max_kw - chp_e > _EPS and hp.max_th_kw - hp_th > _EPS:
                co2_seg_e, v_co2_e = _chp_co2_credit_for_self_powered_hp(
                    chp_e=chp_e,
                    chp=chp,
                    co2_demand_kg=m_co2,
                    max_pure_co2_kg_step=max_pure_co2_step,
                    step_hours=step_hours,
                    p_co2=p_co2,
                )
                if co2_seg_e > _EPS:
                    c_gross_e = (p_gas / chp.eta_elec) + chp.om_eur_per_kwh_e
                    c_coupled = (c_gross_e - v_co2_e) / (r_th + cop)
                    max_e_coupled = min(co2_seg_e, (hp.max_th_kw - hp_th) / cop)
                    candidates.append(
                        (c_coupled, "chp_hp", max_e_coupled * (r_th + cop))
                    )

            # 5) Auxiliary gas boiler
            boiler_rem = boiler_cap_kw - boiler_th
            if boiler_rem > _EPS:
                candidates.append((c_boiler, "boiler", boiler_rem))

            if not candidates:
                raise ValueError(
                    "Insufficient heating capacity to meet greenhouse heat demand "
                    f"at step {t} (remaining demand {q_rem:.4f} kW_th)"
                )

            # Determine cheapest non-buffer supply cost to evaluate buffer hold value
            non_buf_costs = [c for c, src, _ in candidates if src != "buffer"]
            best_non_buf_cost = min(non_buf_costs) if non_buf_costs else math.inf

            # Filter buffer candidate against opportunity cost (reserve for higher future value)
            filtered: list[tuple[float, str, float]] = []
            for cost_val, src, cap_kw in candidates:
                if src == "buffer":
                    if best_non_buf_cost <= buf_avg_cost + _EPS:
                        continue
                    # Compute how much buffer energy to reserve for future steps
                    # strictly more valuable than best_non_buf_cost
                    if ref_displaceable_blocks is not None:
                        reserved_kwh = _estimate_future_profitable_demand_kwh(
                            t_now=t,
                            threshold_cost=best_non_buf_cost,
                            sparse_events=sparse_events,
                            first_event_after=first_event_after,
                            gamma_pows=gamma_pows,
                            v_best_after=v_best_after,
                            max_lookahead_steps=max_lookahead_steps,
                            cap_kwh=e_avail_kwh,
                        )
                    else:
                        reserved_kwh = 0.0
                    usable_now_kw = min(
                        cap_kw, max(0.0, e_avail_kwh - reserved_kwh) / step_hours
                    )
                    if usable_now_kw > _EPS:
                        filtered.append((cost_val, "buffer", usable_now_kw))
                else:
                    filtered.append((cost_val, src, cap_kw))

            filtered.sort(key=lambda item: item[0])
            best_cost, best_src, best_cap = filtered[0]
            take_kw = min(q_rem, best_cap)

            if best_src == "buffer":
                buf_dis += take_kw
                max_dis_kw -= take_kw
                dis_kwh = take_kw * step_hours
                e_avail_kwh = max(0.0, e_avail_kwh - dis_kwh)
                buf_cost_basis_eur = max(
                    0.0, buf_cost_basis_eur - dis_kwh * buf_avg_cost
                )
            elif best_src == "hp":
                hp_th += take_kw
                if best_cost > _EPS:
                    step_blocks.append((take_kw * step_hours, best_cost))
            elif best_src == "chp":
                chp_e += take_kw / r_th
                if best_cost > _EPS:
                    step_blocks.append((take_kw * step_hours, best_cost))
            elif best_src == "chp_hp":
                d_e = take_kw / (r_th + cop)
                chp_e += d_e
                hp_th += d_e * cop
                if best_cost > _EPS:
                    step_blocks.append((take_kw * step_hours, best_cost))
            else:  # boiler
                boiler_th += take_kw
                if best_cost > _EPS:
                    step_blocks.append((take_kw * step_hours, best_cost))

            q_rem -= take_kw

        # ------------------------------------------------------------------
        # Stage 3: Economic positive-cost thermal buffer charging
        # ------------------------------------------------------------------
        if (
            buffer_active
            and buf_dis <= _EPS
            and max_chg_kw > _EPS
            and ref_displaceable_blocks is not None
            and v_best_after[t] > _EPS
        ):
            for _ in range(6):
                if max_chg_kw <= _EPS:
                    break
                chg_candidates: list[tuple[float, str, float]] = []

                hp_rem = hp.max_th_kw - hp_th
                if hp_rem > _EPS:
                    chp_surplus_e = chp_e - (base_elec_load + hp_th / cop)
                    if chp_surplus_e > _EPS:
                        c_hp = p_exp / cop
                        hp_seg = min(hp_rem, chp_surplus_e * cop)
                    else:
                        c_hp = p_imp / cop
                        hp_seg = hp_rem
                    if c_hp < v_best_after[t] - _EPS:
                        chg_candidates.append((c_hp, "hp", hp_seg))

                if chp.p_elec_max_kw - chp_e > _EPS:
                    seg_e, net_cost_e = _chp_next_segment(
                        chp_e=chp_e,
                        chp=chp,
                        elec_load_total_kw=base_elec_load + (hp_th / cop),
                        co2_demand_kg=m_co2,
                        max_pure_co2_kg_step=max_pure_co2_step,
                        step_hours=step_hours,
                        p_imp=p_imp,
                        p_exp=p_exp,
                        p_gas=p_gas,
                        p_co2=p_co2,
                    )
                    if seg_e > _EPS:
                        c_chp_th = net_cost_e / r_th
                        if c_chp_th < v_best_after[t] - _EPS:
                            chg_candidates.append((c_chp_th, "chp", seg_e * r_th))

                if chp.p_elec_max_kw - chp_e > _EPS and hp.max_th_kw - hp_th > _EPS:
                    co2_seg_e, v_co2_e = _chp_co2_credit_for_self_powered_hp(
                        chp_e=chp_e,
                        chp=chp,
                        co2_demand_kg=m_co2,
                        max_pure_co2_kg_step=max_pure_co2_step,
                        step_hours=step_hours,
                        p_co2=p_co2,
                    )
                    if co2_seg_e > _EPS:
                        c_gross_e = (p_gas / chp.eta_elec) + chp.om_eur_per_kwh_e
                        c_coupled = (c_gross_e - v_co2_e) / (r_th + cop)
                        if c_coupled < v_best_after[t] - _EPS:
                            max_e_coupled = min(co2_seg_e, (hp.max_th_kw - hp_th) / cop)
                            chg_candidates.append(
                                (c_coupled, "chp_hp", max_e_coupled * (r_th + cop))
                            )

                if not chg_candidates:
                    break

                chg_candidates.sort(key=lambda item: item[0])
                c_src, src_name, src_cap_kw = chg_candidates[0]

                cur_stored_avail = e_avail_kwh + buf_chg * step_hours
                max_additional_kwh = max_chg_kw * step_hours
                if c_src <= _EPS:
                    profitable_add_kwh = max_additional_kwh
                else:
                    needed_total_kwh = _estimate_future_profitable_demand_kwh(
                        t_now=t,
                        threshold_cost=c_src,
                        sparse_events=sparse_events,
                        first_event_after=first_event_after,
                        gamma_pows=gamma_pows,
                        v_best_after=v_best_after,
                        max_lookahead_steps=max_lookahead_steps,
                        cap_kwh=cur_stored_avail + max_additional_kwh,
                    )
                    profitable_add_kwh = max(0.0, needed_total_kwh - cur_stored_avail)

                if profitable_add_kwh <= _EPS:
                    break

                chg_kw = min(max_chg_kw, src_cap_kw, profitable_add_kwh / step_hours)
                if chg_kw <= _EPS:
                    break

                if src_name == "hp":
                    hp_th += chg_kw
                elif src_name == "chp":
                    chp_e += chg_kw / r_th
                else:
                    d_e = chg_kw / (r_th + cop)
                    chp_e += d_e
                    hp_th += d_e * cop

                buf_chg += chg_kw
                max_chg_kw -= chg_kw
                if c_src > 0.0:
                    buf_cost_basis_eur += chg_kw * step_hours * c_src

        # ------------------------------------------------------------------
        # Stage 4: Exact multi-carrier conservation accounting
        # ------------------------------------------------------------------
        chp_e = chp_e if chp_e > _EPS else 0.0
        hp_th = hp_th if hp_th > _EPS else 0.0
        boiler_th = boiler_th if boiler_th > _EPS else 0.0
        buf_chg = buf_chg if buf_chg > _EPS else 0.0
        buf_dis = buf_dis if buf_dis > _EPS else 0.0
        heat_dumped = heat_dumped if heat_dumped > _EPS else 0.0

        chp_th = chp_e * r_th
        # Enforce exact thermal balance against tiny floating-point drift
        th_diff = (chp_th + hp_th + boiler_th + buf_dis) - (
            q_demand + buf_chg + heat_dumped
        )
        if abs(th_diff) > 0.0:
            if th_diff > 0.0:
                heat_dumped += th_diff
            else:
                boiler_th -= th_diff

        hp_elec = (hp_th / cop) if hp_th > 0.0 else 0.0
        net_grid_kw = (base_elec_load + hp_elec) - chp_e
        if net_grid_kw >= 0.0:
            grid_imp = net_grid_kw if net_grid_kw > _EPS else 0.0
            grid_exp = 0.0
        else:
            grid_imp = 0.0
            neg_grid = -net_grid_kw
            grid_exp = neg_grid if neg_grid > _EPS else 0.0

        # Exact Neumaier compensated update of buffer energy
        if buffer_active:
            step_net_kwh = (buf_chg - buf_dis) * step_hours - standby_loss_kwh
            t_sum = e_cur + step_net_kwh
            if abs(e_cur) >= abs(step_net_kwh):
                e_comp += (e_cur - t_sum) + step_net_kwh
            else:
                e_comp += (step_net_kwh - t_sum) + e_cur
            e_cur = t_sum
            e_next = e_cur + e_comp
            soc_next = e_next / buf.capacity_kwh_th
        else:
            e_next = 0.0
            soc_next = 0.0

        # Exact CO2 mass balance
        chp_fuel_kwh = (chp_e / chp.eta_elec) * step_hours if chp_e > 0.0 else 0.0
        boiler_fuel_kwh = (
            (boiler_th / boiler.eta_boiler) * step_hours if boiler_th > 0.0 else 0.0
        )
        chp_co2_avail = (
            chp_fuel_kwh * chp.gas_co2_kg_per_kwh_fuel * chp.flue_co2_capture_eff
        )
        co2_from_chp = min(m_co2, chp_co2_avail)
        co2_rem_kg = max(0.0, m_co2 - co2_from_chp)
        if max_pure_co2_step is not None:
            co2_purch = min(co2_rem_kg, max_pure_co2_step)
        else:
            co2_purch = co2_rem_kg
        co2_short = max(0.0, co2_rem_kg - co2_purch)

        step_cost = (
            (grid_imp * p_imp - grid_exp * p_exp) * step_hours
            + (chp_fuel_kwh + boiler_fuel_kwh) * p_gas
            + chp_e * step_hours * chp.om_eur_per_kwh_e
            + co2_purch * p_co2
        )

        # Sort displaceable blocks descending by marginal cost
        step_blocks.sort(key=lambda item: item[1], reverse=True)
        displaceable_blocks_out.append(step_blocks)

        hp_elec_list.append(hp_elec)
        hp_th_list.append(hp_th)
        chp_elec_list.append(chp_e)
        chp_th_list.append(chp_th)
        chp_fuel_list.append(chp_fuel_kwh)
        boiler_th_list.append(boiler_th)
        buf_chg_list.append(buf_chg)
        buf_dis_list.append(buf_dis)
        buf_loss_list.append(standby_loss_kwh)
        buf_energy_list.append(e_next)
        buf_soc_list.append(soc_next)
        heat_dumped_list.append(heat_dumped)
        grid_imp_list.append(grid_imp)
        grid_exp_list.append(grid_exp)
        co2_chp_list.append(co2_from_chp)
        co2_purch_list.append(co2_purch)
        co2_short_list.append(co2_short)
        step_cost_list.append(step_cost)

    return _HubRunResult(
        screen_deployed=screen_deployed,
        effective_u_value_w_m2k=effective_u_value_w_m2k,
        gross_heat_demand_kw=gross_heat_demand_kw,
        led_heat_gain_kw=led_heat_gain_kw,
        heat_demand_kw=heat_demand_kw,
        led_kw=led_kw,
        aux_elec_kw=aux_elec_kw,
        hp_cop=hp_cop_series,
        hp_elec_kw=hp_elec_list,
        hp_th_kw=hp_th_list,
        chp_elec_kw=chp_elec_list,
        chp_th_kw=chp_th_list,
        chp_fuel_kwh=chp_fuel_list,
        aux_boiler_th_kw=boiler_th_list,
        buffer_charge_kw=buf_chg_list,
        buffer_discharge_kw=buf_dis_list,
        buffer_standby_loss_kwh=buf_loss_list,
        buffer_energy_kwh=buf_energy_list,
        buffer_soc=buf_soc_list,
        heat_dumped_kw=heat_dumped_list,
        grid_import_kw=grid_imp_list,
        grid_export_kw=grid_exp_list,
        co2_demand_kg=co2_demand_kg,
        co2_from_chp_kg=co2_chp_list,
        co2_purchased_kg=co2_purch_list,
        co2_shortfall_kg=co2_short_list,
        step_net_cost_eur=step_cost_list,
        displaceable_blocks=displaceable_blocks_out,
        buffer_energy_init_kwh=e_init,
        buffer_energy_end_kwh=buf_energy_list[-1] if buf_energy_list else e_init,
        net_cost_eur=math.fsum(step_cost_list),
    )


def _run_flexible_for_led(
    *,
    outdoor_temp_c: list[float],
    solar_irradiance_w_m2: list[float],
    indoor_temp_setpoint_c: list[float],
    led_kw: list[float],
    led_heat_fraction: float,
    gh: _GreenhouseParams,
    explicit_screen: list[bool] | None,
    aux_elec_kw: list[float],
    hp_cop_series: list[float],
    elec_import_price: list[float],
    elec_export_price: list[float],
    gas_price: list[float],
    co2_demand_kg: list[float],
    step_hours: float,
    chp: _ChpParams,
    buf: _BufferParams,
    hp: _HeatPumpParams,
    boiler: _BoilerParams,
    co2_cfg: _Co2Params,
) -> _HubRunResult:
    """Run Pass 1 (no-buffer exact) and Pass 2 (buffer-enabled), picking best."""
    screen, u_eff, gross, led_gain, net_heat = _compute_thermal_arrays(
        outdoor_temp_c,
        solar_irradiance_w_m2,
        indoor_temp_setpoint_c,
        led_kw,
        led_heat_fraction,
        gh,
        explicit_screen,
    )
    pass1 = _run_hub_pass(
        screen_deployed=screen,
        effective_u_value_w_m2k=u_eff,
        gross_heat_demand_kw=gross,
        led_heat_gain_kw=led_gain,
        heat_demand_kw=net_heat,
        led_kw=led_kw,
        aux_elec_kw=aux_elec_kw,
        hp_cop_series=hp_cop_series,
        elec_import_price=elec_import_price,
        elec_export_price=elec_export_price,
        gas_price=gas_price,
        co2_demand_kg=co2_demand_kg,
        step_hours=step_hours,
        chp=chp,
        buf=buf,
        hp=hp,
        boiler=boiler,
        co2_cfg=co2_cfg,
        use_buffer=False,
    )
    if buf.capacity_kwh_th <= 0.0:
        return pass1

    pass2 = _run_hub_pass(
        screen_deployed=screen,
        effective_u_value_w_m2k=u_eff,
        gross_heat_demand_kw=gross,
        led_heat_gain_kw=led_gain,
        heat_demand_kw=net_heat,
        led_kw=led_kw,
        aux_elec_kw=aux_elec_kw,
        hp_cop_series=hp_cop_series,
        elec_import_price=elec_import_price,
        elec_export_price=elec_export_price,
        gas_price=gas_price,
        co2_demand_kg=co2_demand_kg,
        step_hours=step_hours,
        chp=chp,
        buf=buf,
        hp=hp,
        boiler=boiler,
        co2_cfg=co2_cfg,
        use_buffer=True,
        ref_displaceable_blocks=pass1.displaceable_blocks,
    )
    # Strict dominance guarantee: never accept a buffer schedule worse than no-buffer
    if pass2.net_cost_eur <= pass1.net_cost_eur + _EPS:
        return pass2
    return pass1


def _compute_kpis(
    *,
    run: _HubRunResult,
    elec_import_price: list[float],
    elec_export_price: list[float],
    gas_price: list[float],
    grid_co2_kg_per_kwh: list[float],
    step_hours: float,
    chp: _ChpParams,
    boiler: _BoilerParams,
    co2_cfg: _Co2Params,
    dli_satisfaction_rate: float,
    include_flex_fields: bool,
) -> dict[str, Any]:
    n_steps = len(run.heat_demand_kw)
    elec_imp_cost = math.fsum(
        run.grid_import_kw[t] * step_hours * elec_import_price[t]
        for t in range(n_steps)
    )
    elec_exp_rev = math.fsum(
        run.grid_export_kw[t] * step_hours * elec_export_price[t]
        for t in range(n_steps)
    )
    boiler_fuel_kwh = [
        (run.aux_boiler_th_kw[t] / boiler.eta_boiler) * step_hours
        for t in range(n_steps)
    ]
    gas_cost = math.fsum(
        (run.chp_fuel_kwh[t] + boiler_fuel_kwh[t]) * gas_price[t]
        for t in range(n_steps)
    )
    chp_om_cost = math.fsum(
        run.chp_elec_kw[t] * step_hours * chp.om_eur_per_kwh_e for t in range(n_steps)
    )
    total_co2_demand = math.fsum(run.co2_demand_kg)
    total_co2_chp = math.fsum(run.co2_from_chp_kg)
    total_co2_purch = math.fsum(run.co2_purchased_kg)
    total_co2_short = math.fsum(run.co2_shortfall_kg)
    pure_co2_cost = total_co2_purch * co2_cfg.pure_co2_eur_per_kg

    co2_coverage = (
        (total_co2_chp + total_co2_purch) / total_co2_demand
        if total_co2_demand > _EPS
        else 1.0
    )
    grid_co2 = math.fsum(
        (run.grid_import_kw[t] - run.grid_export_kw[t])
        * step_hours
        * grid_co2_kg_per_kwh[t]
        for t in range(n_steps)
    )
    gas_co2 = math.fsum(
        run.chp_fuel_kwh[t] * chp.gas_co2_kg_per_kwh_fuel
        + boiler_fuel_kwh[t] * boiler.gas_co2_kg_per_kwh_fuel
        for t in range(n_steps)
    )
    total_net_co2 = grid_co2 + gas_co2 + total_co2_purch

    kpis: dict[str, Any] = {
        "net_cost_eur": run.net_cost_eur,
        "elec_import_cost_eur": elec_imp_cost,
        "elec_export_revenue_eur": elec_exp_rev,
        "gas_cost_eur": gas_cost,
        "chp_om_cost_eur": chp_om_cost,
        "pure_co2_cost_eur": pure_co2_cost,
        "total_heat_demand_kwh": math.fsum(q * step_hours for q in run.heat_demand_kw),
        "total_boiler_th_kwh": math.fsum(q * step_hours for q in run.aux_boiler_th_kw),
        "total_grid_import_kwh": math.fsum(p * step_hours for p in run.grid_import_kw),
        "total_grid_export_kwh": math.fsum(p * step_hours for p in run.grid_export_kw),
        "peak_grid_import_kw": max(run.grid_import_kw, default=0.0),
        "peak_grid_export_kw": max(run.grid_export_kw, default=0.0),
        "dli_satisfaction_rate": dli_satisfaction_rate,
        "co2_demand_kg": total_co2_demand,
        "co2_from_chp_kg": total_co2_chp,
        "co2_purchased_kg": total_co2_purch,
        "co2_shortfall_kg": total_co2_short,
        "co2_enrichment_coverage": co2_coverage,
        "grid_co2_emissions_kg": grid_co2,
        "gas_co2_emissions_kg": gas_co2,
        "total_net_co2_emissions_kg": total_net_co2,
    }
    if include_flex_fields:
        kpis.update(
            {
                "spark_spread_export_revenue_eur": elec_exp_rev,
                "total_chp_elec_kwh": math.fsum(
                    p * step_hours for p in run.chp_elec_kw
                ),
                "total_chp_th_kwh": math.fsum(q * step_hours for q in run.chp_th_kw),
                "total_hp_elec_kwh": math.fsum(p * step_hours for p in run.hp_elec_kw),
                "total_hp_th_kwh": math.fsum(q * step_hours for q in run.hp_th_kw),
                "total_buffer_charge_kwh": math.fsum(
                    q * step_hours for q in run.buffer_charge_kw
                ),
                "total_buffer_discharge_kwh": math.fsum(
                    q * step_hours for q in run.buffer_discharge_kw
                ),
                "total_buffer_standby_loss_kwh": math.fsum(run.buffer_standby_loss_kwh),
                "buffer_energy_init_kwh": run.buffer_energy_init_kwh,
                "buffer_energy_end_kwh": run.buffer_energy_end_kwh,
                "total_heat_dumped_kwh": math.fsum(
                    q * step_hours for q in run.heat_dumped_kw
                ),
                "chp_co2_share": (
                    total_co2_chp / total_co2_demand if total_co2_demand > _EPS else 0.0
                ),
            }
        )
    return kpis


def _compute_conservation(run: _HubRunResult, step_hours: float) -> dict[str, Any]:
    n_steps = len(run.heat_demand_kw)
    max_elec_res = 0.0
    max_th_res = 0.0
    max_co2_res = 0.0

    for t in range(n_steps):
        elec_res = abs(
            (run.grid_import_kw[t] - run.grid_export_kw[t] + run.chp_elec_kw[t])
            - (run.led_kw[t] + run.hp_elec_kw[t] + run.aux_elec_kw[t])
        )
        if elec_res > max_elec_res:
            max_elec_res = elec_res

        th_res = abs(
            (
                run.chp_th_kw[t]
                + run.hp_th_kw[t]
                + run.aux_boiler_th_kw[t]
                + run.buffer_discharge_kw[t]
            )
            - (run.heat_demand_kw[t] + run.buffer_charge_kw[t] + run.heat_dumped_kw[t])
        )
        if th_res > max_th_res:
            max_th_res = th_res

        co2_res = abs(
            (run.co2_from_chp_kg[t] + run.co2_purchased_kg[t] + run.co2_shortfall_kg[t])
            - run.co2_demand_kg[t]
        )
        if co2_res > max_co2_res:
            max_co2_res = co2_res

    horizon_elec_res = abs(
        (
            math.fsum(p * step_hours for p in run.grid_import_kw)
            - math.fsum(p * step_hours for p in run.grid_export_kw)
            + math.fsum(p * step_hours for p in run.chp_elec_kw)
        )
        - (
            math.fsum(p * step_hours for p in run.led_kw)
            + math.fsum(p * step_hours for p in run.hp_elec_kw)
            + math.fsum(p * step_hours for p in run.aux_elec_kw)
        )
    )
    horizon_th_res = abs(
        (
            math.fsum(q * step_hours for q in run.chp_th_kw)
            + math.fsum(q * step_hours for q in run.hp_th_kw)
            + math.fsum(q * step_hours for q in run.aux_boiler_th_kw)
            + math.fsum(q * step_hours for q in run.buffer_discharge_kw)
        )
        - (
            math.fsum(q * step_hours for q in run.heat_demand_kw)
            + math.fsum(q * step_hours for q in run.buffer_charge_kw)
            + math.fsum(q * step_hours for q in run.heat_dumped_kw)
        )
    )
    expected_buf_delta = math.fsum(
        (run.buffer_charge_kw[t] - run.buffer_discharge_kw[t]) * step_hours
        - run.buffer_standby_loss_kwh[t]
        for t in range(n_steps)
    )
    actual_buf_delta = run.buffer_energy_end_kwh - run.buffer_energy_init_kwh
    horizon_buf_res = abs(actual_buf_delta - expected_buf_delta)

    horizon_co2_res = abs(
        (
            math.fsum(run.co2_from_chp_kg)
            + math.fsum(run.co2_purchased_kg)
            + math.fsum(run.co2_shortfall_kg)
        )
        - math.fsum(run.co2_demand_kg)
    )

    elec_scale = max(
        1.0,
        math.fsum(
            (abs(run.led_kw[t]) + abs(run.hp_elec_kw[t]) + abs(run.chp_elec_kw[t]))
            * step_hours
            for t in range(n_steps)
        ),
    )
    th_scale = max(
        1.0,
        math.fsum(
            (
                abs(run.heat_demand_kw[t])
                + abs(run.chp_th_kw[t])
                + abs(run.buffer_charge_kw[t])
            )
            * step_hours
            for t in range(n_steps)
        ),
    )
    buf_scale = max(
        1.0,
        abs(run.buffer_energy_init_kwh),
        abs(run.buffer_energy_end_kwh),
        math.fsum(
            (run.buffer_charge_kw[t] + run.buffer_discharge_kw[t]) * step_hours
            for t in range(n_steps)
        ),
    )
    co2_scale = max(1.0, math.fsum(run.co2_demand_kg))

    all_balanced = (
        max_elec_res <= _CONSERVATION_TOL
        and max_th_res <= _CONSERVATION_TOL
        and max_co2_res <= _CONSERVATION_TOL
        and horizon_elec_res <= max(_CONSERVATION_TOL, 1e-12 * elec_scale)
        and horizon_th_res <= max(_CONSERVATION_TOL, 1e-12 * th_scale)
        and horizon_buf_res <= max(_CONSERVATION_TOL, 1e-12 * buf_scale)
        and horizon_co2_res <= max(_CONSERVATION_TOL, 1e-12 * co2_scale)
    )
    return {
        "max_elec_balance_residual_kw": max_elec_res,
        "max_thermal_balance_residual_kw": max_th_res,
        "max_co2_balance_residual_kg": max_co2_res,
        "horizon_elec_balance_residual_kwh": horizon_elec_res,
        "horizon_thermal_balance_residual_kwh": horizon_th_res,
        "horizon_buffer_energy_residual_kwh": horizon_buf_res,
        "horizon_co2_balance_residual_kg": horizon_co2_res,
        "all_balanced": all_balanced,
    }


# ---------------------------------------------------------------------------
# Public Component 4: Full Multi-Carrier Greenhouse Hub Simulation
# ---------------------------------------------------------------------------
def simulate_greenhouse_energy_hub(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate a Dutch horticultural greenhouse multi-energy hub vs. baseline.

    Co-optimizes price-responsive LED supplemental lighting (PAR/DLI), gas CHP
    (power + heat + purified flue-gas CO2), insulated thermal buffer with
    exponential standby decay, electric heat pump, auxiliary gas boiler, and
    purchased pure liquid CO2 against a fixed-schedule boiler-only baseline.

    Args:
        payload: Dict containing required time series (``outdoor_temp_c``,
            ``solar_irradiance_w_m2``, ``elec_price_eur_per_kwh``) and optional
            scalar/series inputs (``step_hours``, ``start_hour_of_day``,
            ``elec_export_price_eur_per_kwh``, ``gas_price_eur_per_kwh``,
            ``indoor_temp_setpoint_c``, ``co2_demand_kg_per_hour``,
            ``aux_elec_kw``, ``grid_co2_kg_per_kwh``, ``screen_deployed``) and
            optional asset dicts (``greenhouse``, ``lighting``, ``chp``,
            ``thermal_buffer``, ``heat_pump``, ``aux_boiler``, ``co2``).

    Returns:
        Dict with ``horizon``, ``lighting``, ``baseline``, ``flexible``,
        ``deltas``, and ``conservation`` sections.
    """
    data = _require_mapping(payload, "payload")
    step_hours, steps_per_day = _validate_step_hours(data.get("step_hours", 1.0))
    start_hour = _require_float(
        data.get("start_hour_of_day", 0.0),
        "start_hour_of_day",
        min_value=0.0,
        max_value=_HOURS_PER_DAY,
        strict_max=True,
    )

    outdoor = _require_series(data.get("outdoor_temp_c"), "outdoor_temp_c")
    n_steps = len(outdoor)
    solar = _require_series(
        data.get("solar_irradiance_w_m2"),
        "solar_irradiance_w_m2",
        expected_len=n_steps,
        min_value=0.0,
    )
    elec_import = _require_series(
        data.get("elec_price_eur_per_kwh"),
        "elec_price_eur_per_kwh",
        expected_len=n_steps,
    )
    if data.get("elec_export_price_eur_per_kwh") is None:
        elec_export = list(elec_import)
    else:
        elec_export = _resolve_scalar_or_series(
            data["elec_export_price_eur_per_kwh"],
            "elec_export_price_eur_per_kwh",
            n_steps,
        )
    for t in range(n_steps):
        if elec_export[t] > elec_import[t] + _EPS:
            raise ValueError(
                f"elec_export_price_eur_per_kwh[{t}] ({elec_export[t]}) cannot exceed "
                f"elec_price_eur_per_kwh[{t}] ({elec_import[t]})"
            )

    gas_price = _resolve_scalar_or_series(
        data.get("gas_price_eur_per_kwh", _DEFAULT_GAS_PRICE_EUR_PER_KWH),
        "gas_price_eur_per_kwh",
        n_steps,
        min_value=0.0,
    )
    setpoint = _resolve_scalar_or_series(
        data.get("indoor_temp_setpoint_c", _DEFAULT_INDOOR_TEMP_SETPOINT_C),
        "indoor_temp_setpoint_c",
        n_steps,
    )
    aux_elec = _resolve_scalar_or_series(
        data.get("aux_elec_kw", 0.0),
        "aux_elec_kw",
        n_steps,
        min_value=0.0,
    )
    grid_co2_ef = _resolve_scalar_or_series(
        data.get("grid_co2_kg_per_kwh", _DEFAULT_GRID_CO2_KG_PER_KWH),
        "grid_co2_kg_per_kwh",
        n_steps,
        min_value=0.0,
    )

    explicit_screen: list[bool] | None = None
    if data.get("screen_deployed") is not None:
        raw_scr = data["screen_deployed"]
        if isinstance(raw_scr, (str, bytes, Mapping)) or not isinstance(
            raw_scr, Sequence
        ):
            raise ValueError("screen_deployed must be a sequence of booleans")
        if len(raw_scr) != n_steps:
            raise ValueError(
                f"screen_deployed length ({len(raw_scr)}) does not match horizon ({n_steps})"
            )
        explicit_screen = [
            _require_bool(v, f"screen_deployed[{i}]") for i, v in enumerate(raw_scr)
        ]

    gh = _parse_greenhouse(data.get("greenhouse"))
    lighting = _parse_lighting(data.get("lighting"))
    chp = _parse_chp(data.get("chp"))
    buf = _parse_buffer(data.get("thermal_buffer"))
    hp = _parse_heat_pump(data.get("heat_pump"))
    boiler = _parse_boiler(data.get("aux_boiler"))
    co2_cfg = _parse_co2(data.get("co2"))

    # Resolve exogenous per-step CO2 demand (kg per step)
    if data.get("co2_demand_kg_per_hour") is not None:
        co2_rate_kg_h = _resolve_scalar_or_series(
            data["co2_demand_kg_per_hour"],
            "co2_demand_kg_per_hour",
            n_steps,
            min_value=0.0,
        )
        co2_demand_kg = [rate * step_hours for rate in co2_rate_kg_h]
    elif gh.co2_dosing_g_per_m2_h > 0.0:
        dosing_kg_h = (gh.co2_dosing_g_per_m2_h * gh.floor_area_m2) / 1000.0
        co2_demand_kg = [
            (
                dosing_kg_h * step_hours
                if _is_in_photoperiod(
                    start_hour + t * step_hours,
                    lighting.photoperiod_start_hour,
                    lighting.photoperiod_end_hour,
                )
                else 0.0
            )
            for t in range(n_steps)
        ]
    else:
        co2_demand_kg = [0.0] * n_steps

    # Step 1: Lighting baseline vs price-responsive flexible schedule
    lighting_res = _compute_lighting_core(
        solar_irradiance_w_m2=solar,
        elec_price_eur_per_kwh=elec_import,
        step_hours=step_hours,
        steps_per_day=steps_per_day,
        start_hour_of_day=start_hour,
        gh=gh,
        lighting=lighting,
    )
    baseline_led_kw: list[float] = lighting_res["baseline_led_kw"]
    flexible_led_kw: list[float] = lighting_res["flexible_led_kw"]

    # Step 2: Heat pump COP profile (already validated in _parse_heat_pump)
    if not hp.use_ambient_cop:
        hp_cop_series = [hp.cop_nominal] * n_steps
    else:
        ref_lift = max(_MIN_CARNOT_DELTA_K, hp.supply_temp_c - hp.ref_outdoor_temp_c)
        hp_nom = hp.cop_nominal
        hp_cmin = hp.cop_min
        hp_cmax = hp.cop_max
        hp_tsup = hp.supply_temp_c
        hp_cop_series = [
            min(
                hp_cmax,
                max(
                    hp_cmin,
                    hp_nom * (ref_lift / max(_MIN_CARNOT_DELTA_K, hp_tsup - t_out)),
                ),
            )
            for t_out in outdoor
        ]

    # Step 3: Baseline simulation (fixed LED, boiler-only heat, pure CO2, no buffer/CHP/HP)
    base_screen, base_u, base_gross, base_led_gain, base_heat = _compute_thermal_arrays(
        outdoor,
        solar,
        setpoint,
        baseline_led_kw,
        lighting.led_heat_fraction,
        gh,
        explicit_screen,
    )
    if boiler.max_th_kw is not None:
        peak_base_heat = max(base_heat, default=0.0)
        if peak_base_heat > boiler.max_th_kw + _EPS:
            raise ValueError(
                f"aux_boiler.max_th_kw ({boiler.max_th_kw}) is insufficient to cover "
                f"peak baseline greenhouse heat demand ({peak_base_heat:.4f} kW_th)"
            )

    zero_chp = _ChpParams(
        p_elec_max_kw=0.0,
        eta_elec=chp.eta_elec,
        eta_th=chp.eta_th,
        gas_co2_kg_per_kwh_fuel=chp.gas_co2_kg_per_kwh_fuel,
        flue_co2_capture_eff=chp.flue_co2_capture_eff,
        om_eur_per_kwh_e=chp.om_eur_per_kwh_e,
    )
    base_run = _run_baseline_pass(
        screen_deployed=base_screen,
        effective_u_value_w_m2k=base_u,
        gross_heat_demand_kw=base_gross,
        led_heat_gain_kw=base_led_gain,
        heat_demand_kw=base_heat,
        led_kw=baseline_led_kw,
        aux_elec_kw=aux_elec,
        hp_cop_series=hp_cop_series,
        elec_import_price=elec_import,
        gas_price=gas_price,
        co2_demand_kg=co2_demand_kg,
        step_hours=step_hours,
        boiler=boiler,
        co2_cfg=co2_cfg,
    )

    # Step 4: Flexible hub simulation with price-shifted LED
    flex_run: _HubRunResult | None = None
    try:
        flex_run = _run_flexible_for_led(
            outdoor_temp_c=outdoor,
            solar_irradiance_w_m2=solar,
            indoor_temp_setpoint_c=setpoint,
            led_kw=flexible_led_kw,
            led_heat_fraction=lighting.led_heat_fraction,
            gh=gh,
            explicit_screen=explicit_screen,
            aux_elec_kw=aux_elec,
            hp_cop_series=hp_cop_series,
            elec_import_price=elec_import,
            elec_export_price=elec_export,
            gas_price=gas_price,
            co2_demand_kg=co2_demand_kg,
            step_hours=step_hours,
            chp=chp,
            buf=buf,
            hp=hp,
            boiler=boiler,
            co2_cfg=co2_cfg,
        )
    except ValueError:
        flex_run = None

    # Guard coupled thermal-LED tradeoff: if shifting LED waste heat away from
    # cold heating hours ever raised total hub net cost above baseline (or
    # exceeded a tight boiler capacity), retain baseline LED schedule for the
    # flexible hub so flexible_cost <= baseline_cost holds unconditionally.
    if flex_run is None or flex_run.net_cost_eur > base_run.net_cost_eur + _EPS:
        alt_run = _run_flexible_for_led(
            outdoor_temp_c=outdoor,
            solar_irradiance_w_m2=solar,
            indoor_temp_setpoint_c=setpoint,
            led_kw=baseline_led_kw,
            led_heat_fraction=lighting.led_heat_fraction,
            gh=gh,
            explicit_screen=explicit_screen,
            aux_elec_kw=aux_elec,
            hp_cop_series=hp_cop_series,
            elec_import_price=elec_import,
            elec_export_price=elec_export,
            gas_price=gas_price,
            co2_demand_kg=co2_demand_kg,
            step_hours=step_hours,
            chp=chp,
            buf=buf,
            hp=hp,
            boiler=boiler,
            co2_cfg=co2_cfg,
        )
        if flex_run is None or alt_run.net_cost_eur < flex_run.net_cost_eur:
            flex_run = alt_run
            lighting_res = _summarize_lighting(
                solar_ppfd=lighting_res["solar_ppfd_umol_m2s"],
                baseline_led_kw=baseline_led_kw,
                flexible_led_kw=list(baseline_led_kw),
                base_total_ppfd=lighting_res["baseline_total_ppfd_umol_m2s"],
                flex_total_ppfd=list(lighting_res["baseline_total_ppfd_umol_m2s"]),
                daily_solar_dli=lighting_res["daily_solar_dli_mol_m2_day"],
                daily_base_dli=lighting_res["daily_baseline_dli_mol_m2_day"],
                daily_flex_dli=list(lighting_res["daily_baseline_dli_mol_m2_day"]),
                elec_price_eur_per_kwh=elec_import,
                step_hours=step_hours,
                dli_target=lighting.dli_target_mol_m2_day,
            )

    # Step 5: KPIs, baseline deltas, and exact conservation verification
    base_kpis = _compute_kpis(
        run=base_run,
        elec_import_price=elec_import,
        elec_export_price=elec_export,
        gas_price=gas_price,
        grid_co2_kg_per_kwh=grid_co2_ef,
        step_hours=step_hours,
        chp=zero_chp,
        boiler=boiler,
        co2_cfg=co2_cfg,
        dli_satisfaction_rate=lighting_res["baseline_dli_satisfaction_rate"],
        include_flex_fields=False,
    )
    flex_kpis = _compute_kpis(
        run=flex_run,
        elec_import_price=elec_import,
        elec_export_price=elec_export,
        gas_price=gas_price,
        grid_co2_kg_per_kwh=grid_co2_ef,
        step_hours=step_hours,
        chp=chp,
        boiler=boiler,
        co2_cfg=co2_cfg,
        dli_satisfaction_rate=lighting_res["flexible_dli_satisfaction_rate"],
        include_flex_fields=True,
    )
    conservation = _compute_conservation(flex_run, step_hours)

    net_cost_savings = _snap_zero(base_kpis["net_cost_eur"] - flex_kpis["net_cost_eur"])
    base_cost_abs = abs(base_kpis["net_cost_eur"])
    net_cost_savings_pct = (
        (net_cost_savings / base_cost_abs) * 100.0 if base_cost_abs > _EPS else 0.0
    )

    deltas = {
        "net_cost_savings_eur": net_cost_savings,
        "net_cost_savings_pct": net_cost_savings_pct,
        "lighting_cost_savings_eur": lighting_res["lighting_cost_savings_eur"],
        "spark_spread_export_revenue_eur": flex_kpis["spark_spread_export_revenue_eur"],
        "peak_grid_import_delta_kw": _snap_zero(
            flex_kpis["peak_grid_import_kw"] - base_kpis["peak_grid_import_kw"]
        ),
        "peak_grid_export_delta_kw": _snap_zero(
            flex_kpis["peak_grid_export_kw"] - base_kpis["peak_grid_export_kw"]
        ),
        "dli_satisfaction_delta": _snap_zero(
            flex_kpis["dli_satisfaction_rate"] - base_kpis["dli_satisfaction_rate"]
        ),
        "co2_enrichment_coverage_delta": _snap_zero(
            flex_kpis["co2_enrichment_coverage"] - base_kpis["co2_enrichment_coverage"]
        ),
        "pure_co2_avoided_kg": _snap_zero(
            base_kpis["co2_purchased_kg"] - flex_kpis["co2_purchased_kg"]
        ),
        "net_co2_emissions_delta_kg": _snap_zero(
            flex_kpis["total_net_co2_emissions_kg"]
            - base_kpis["total_net_co2_emissions_kg"]
        ),
    }

    return {
        "horizon": {
            "n_steps": n_steps,
            "step_hours": step_hours,
            "n_days": len(lighting_res["daily_solar_dli_mol_m2_day"]),
        },
        "lighting": lighting_res,
        "baseline": {
            "timeseries": {
                "screen_deployed": base_run.screen_deployed,
                "effective_u_value_w_m2k": base_run.effective_u_value_w_m2k,
                "gross_heat_demand_kw": base_run.gross_heat_demand_kw,
                "led_heat_gain_kw": base_run.led_heat_gain_kw,
                "heat_demand_kw": base_run.heat_demand_kw,
                "led_kw": base_run.led_kw,
                "aux_elec_kw": base_run.aux_elec_kw,
                "aux_boiler_th_kw": base_run.aux_boiler_th_kw,
                "grid_import_kw": base_run.grid_import_kw,
                "grid_export_kw": base_run.grid_export_kw,
                "co2_demand_kg": base_run.co2_demand_kg,
                "co2_from_chp_kg": base_run.co2_from_chp_kg,
                "co2_purchased_kg": base_run.co2_purchased_kg,
                "co2_shortfall_kg": base_run.co2_shortfall_kg,
                "step_net_cost_eur": base_run.step_net_cost_eur,
            },
            "kpis": base_kpis,
        },
        "flexible": {
            "timeseries": {
                "screen_deployed": flex_run.screen_deployed,
                "effective_u_value_w_m2k": flex_run.effective_u_value_w_m2k,
                "gross_heat_demand_kw": flex_run.gross_heat_demand_kw,
                "led_heat_gain_kw": flex_run.led_heat_gain_kw,
                "heat_demand_kw": flex_run.heat_demand_kw,
                "led_kw": flex_run.led_kw,
                "aux_elec_kw": flex_run.aux_elec_kw,
                "hp_cop": flex_run.hp_cop,
                "hp_elec_kw": flex_run.hp_elec_kw,
                "hp_th_kw": flex_run.hp_th_kw,
                "chp_elec_kw": flex_run.chp_elec_kw,
                "chp_th_kw": flex_run.chp_th_kw,
                "chp_fuel_kwh": flex_run.chp_fuel_kwh,
                "aux_boiler_th_kw": flex_run.aux_boiler_th_kw,
                "buffer_charge_kw": flex_run.buffer_charge_kw,
                "buffer_discharge_kw": flex_run.buffer_discharge_kw,
                "buffer_standby_loss_kwh": flex_run.buffer_standby_loss_kwh,
                "buffer_energy_kwh": flex_run.buffer_energy_kwh,
                "buffer_soc": flex_run.buffer_soc,
                "heat_dumped_kw": flex_run.heat_dumped_kw,
                "grid_import_kw": flex_run.grid_import_kw,
                "grid_export_kw": flex_run.grid_export_kw,
                "co2_demand_kg": flex_run.co2_demand_kg,
                "co2_from_chp_kg": flex_run.co2_from_chp_kg,
                "co2_purchased_kg": flex_run.co2_purchased_kg,
                "co2_shortfall_kg": flex_run.co2_shortfall_kg,
                "step_net_cost_eur": flex_run.step_net_cost_eur,
            },
            "kpis": flex_kpis,
        },
        "deltas": deltas,
        "conservation": conservation,
    }
