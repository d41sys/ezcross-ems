"""Agrivoltaics (Agri-PV) bifacial PV, crop PAR/DLI microclimate, and co-optimization.

Pure standard-library calculation engine (zero external dependencies, zero DB/I/O,
exclusively ``math.fsum`` for floating-point summation, strict dict-in / dict-out
contracts) implementing:

1. Solar position geometry, Marion/Lorenzo horizontal single-axis backtracking
   (exact zero row-to-row beam self-shading), Hottel 2D crossed-string view-factor
   bifacial front/rear irradiance with hub-height self-shadow decoupling, and
   Faiman cell-temperature + inverter clipping power model.
2. Ground-level shaded/unshaded irradiance conservation, PAR/PPFD/DLI conversion,
   Michaelis-Menten + photoinhibition crop light-response yield model for
   shade-tolerant and sun-loving European crops, evapotranspiration (ET) irrigation
   water savings, DIN SPEC 91434 compliance (yield ratio >= 0.66), and Land
   Equivalent Ratio (LER).
3. Dual-harvest (electricity + crop + water - DIN non-compliance) dynamic tracker
   tilt co-optimization comparing fixed-tilt baseline, PV-only backtracking, and
   crop-aware dynamic co-optimization (including negative-EPEX knife-edge
   feathering and low-DLI tilt shifting).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physics, agronomic, and compliance constants
# ---------------------------------------------------------------------------
DIN_SPEC_91434_MIN_YIELD_RATIO: float = 0.66
DEFAULT_MAX_CROP_YIELD_RATIO: float = 1.15
DEFAULT_PAR_CONVERSION_UMOL_PER_J: float = 2.04  # umol/(m^2*s) per W/m^2 GHI
DEFAULT_SOLAR_CONSTANT_W_M2: float = 1366.1
DEFAULT_FAIMAN_U0: float = 25.0  # W/(m^2*K)
DEFAULT_FAIMAN_U1: float = 6.84  # W/(m^2*K*(m/s))
DEFAULT_TEMP_COEFF_PER_C: float = -0.0035  # 1/degC (N-type bifacial silicon)
DEFAULT_ALBEDO: float = 0.25
DEFAULT_BIFACIALITY: float = 0.75
DEFAULT_STRUCTURAL_SHADING_LOSS: float = 0.05
DEFAULT_SYSTEM_LOSS_FRACTION: float = 0.06
DEFAULT_INVERTER_EFFICIENCY: float = 0.975
DEFAULT_DC_AC_RATIO: float = 1.15
DEFAULT_COLLECTOR_WIDTH_M: float = 2.0
DEFAULT_ROW_PITCH_M: float = 5.0
DEFAULT_HUB_HEIGHT_M: float = 2.5
DEFAULT_AXIS_AZIMUTH_DEG: float = 180.0  # North-South horizontal tracker axis
DEFAULT_MAX_TILT_DEG: float = 60.0
DEFAULT_FIXED_TILT_DEG: float = 20.0
DEFAULT_REFERENCE_PV_GCR: float = 0.50
DEFAULT_AMBIENT_TEMP_C: float = 20.0
DEFAULT_WIND_SPEED_M_S: float = 2.0
DEFAULT_DC_CAPACITY_KW: float = 100.0
DEFAULT_LAND_AREA_HA: float = 1.0
DEFAULT_WATER_PRICE_EUR_PER_M3: float = 0.45
DEFAULT_DIN_PENALTY_EUR_PER_HA_YR: float = 2500.0
DEFAULT_TILT_STEP_DEG: float = 15.0
DEFAULT_MAX_COORD_SWEEPS: int = 6
_MAX_ET_REDUCTION_FRACTION: float = 0.45
_MAX_PHOTOINHIBITION_LOSS: float = 0.45
_HOURS_PER_YEAR: float = 8760.0
_PPFD_TO_DLI_PER_HOUR: float = 0.0036  # 3600 s/h * 1e-6 mol/umol
_EPS: float = 1e-12


@dataclass(frozen=True)
class CropPreset:
    """Agronomic light-response, yield, and evapotranspiration parameters."""

    name: str
    shade_tolerance: str
    dli_half_sat_mol_m2_day: float
    dli_optimal_mol_m2_day: float
    dli_photoinhibition_mol_m2_day: float
    photoinhibition_penalty_per_mol: float
    reference_yield_t_ha: float
    crop_price_eur_per_t: float
    baseline_irrigation_m3_ha_yr: float
    water_saving_sensitivity: float


CROP_PRESETS: dict[str, CropPreset] = {
    "lettuce": CropPreset(
        name="lettuce",
        shade_tolerance="shade_tolerant",
        dli_half_sat_mol_m2_day=6.0,
        dli_optimal_mol_m2_day=15.0,
        dli_photoinhibition_mol_m2_day=26.0,
        photoinhibition_penalty_per_mol=0.012,
        reference_yield_t_ha=32.0,
        crop_price_eur_per_t=850.0,
        baseline_irrigation_m3_ha_yr=2800.0,
        water_saving_sensitivity=0.35,
    ),
    "berries": CropPreset(
        name="berries",
        shade_tolerance="shade_tolerant",
        dli_half_sat_mol_m2_day=7.5,
        dli_optimal_mol_m2_day=18.0,
        dli_photoinhibition_mol_m2_day=30.0,
        photoinhibition_penalty_per_mol=0.010,
        reference_yield_t_ha=16.0,
        crop_price_eur_per_t=3200.0,
        baseline_irrigation_m3_ha_yr=3400.0,
        water_saving_sensitivity=0.32,
    ),
    "potato": CropPreset(
        name="potato",
        shade_tolerance="moderate",
        dli_half_sat_mol_m2_day=10.0,
        dli_optimal_mol_m2_day=24.0,
        dli_photoinhibition_mol_m2_day=45.0,
        photoinhibition_penalty_per_mol=0.004,
        reference_yield_t_ha=48.0,
        crop_price_eur_per_t=280.0,
        baseline_irrigation_m3_ha_yr=2500.0,
        water_saving_sensitivity=0.28,
    ),
    "wheat": CropPreset(
        name="wheat",
        shade_tolerance="sun_loving",
        dli_half_sat_mol_m2_day=12.0,
        dli_optimal_mol_m2_day=28.0,
        dli_photoinhibition_mol_m2_day=52.0,
        photoinhibition_penalty_per_mol=0.002,
        reference_yield_t_ha=9.0,
        crop_price_eur_per_t=240.0,
        baseline_irrigation_m3_ha_yr=1500.0,
        water_saving_sensitivity=0.22,
    ),
    "maize": CropPreset(
        name="maize",
        shade_tolerance="sun_loving",
        dli_half_sat_mol_m2_day=15.0,
        dli_optimal_mol_m2_day=34.0,
        dli_photoinhibition_mol_m2_day=65.0,
        photoinhibition_penalty_per_mol=0.001,
        reference_yield_t_ha=13.5,
        crop_price_eur_per_t=220.0,
        baseline_irrigation_m3_ha_yr=3000.0,
        water_saving_sensitivity=0.25,
    ),
}

_VALID_TRACKING_MODES: frozenset[str] = frozenset(
    {"backtracking", "true_tracking", "fixed_tilt", "explicit_angle"}
)


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_val is not None:
        if strict_min and fval <= min_val:
            raise ValueError(f"{name} must be > {min_val}, got {fval}")
        if not strict_min and fval < min_val:
            raise ValueError(f"{name} must be >= {min_val}, got {fval}")
    if max_val is not None:
        if strict_max and fval >= max_val:
            raise ValueError(f"{name} must be < {max_val}, got {fval}")
        if not strict_max and fval > max_val:
            raise ValueError(f"{name} must be <= {max_val}, got {fval}")
    return fval


def _require_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_val is not None and value < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {value}")
    if max_val is not None and value > max_val:
        raise ValueError(f"{name} must be <= {max_val}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    non_empty: bool = True,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if non_empty and len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                max_val=max_val,
            )
        )
    return out


def _resolve_scalar_or_series(
    params: Mapping[str, Any],
    key: str,
    default: float,
    length: int,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
) -> list[float]:
    if key not in params or params[key] is None:
        return [default] * length
    raw = params[key]
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = _require_finite_float(raw, key, min_val=min_val, max_val=max_val)
        return [val] * length
    seq = _require_float_sequence(raw, key, min_val=min_val, max_val=max_val)
    if len(seq) != length:
        raise ValueError(
            f"{key} length ({len(seq)}) must match series length ({length})"
        )
    return seq


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


# ---------------------------------------------------------------------------
# Internal solar, view-factor, and crop physics primitives
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _ArrayGeometryConfig:
    collector_width_m: float
    row_pitch_m: float
    gcr: float
    hub_height_m: float
    axis_azimuth_deg: float
    max_tilt_deg: float
    albedo: float
    bifaciality: float
    structural_shading_loss: float
    faiman_u0: float
    faiman_u1: float
    dc_capacity_kw: float
    inverter_ac_kw: float
    inverter_efficiency: float
    temp_coeff_per_c: float
    system_loss_fraction: float
    self_shadow_height_factor: float


def _parse_array_config(params: Mapping[str, Any]) -> _ArrayGeometryConfig:
    collector_width_m = _require_finite_float(
        params.get("collector_width_m", DEFAULT_COLLECTOR_WIDTH_M),
        "collector_width_m",
        min_val=0.0,
        strict_min=True,
    )
    has_pitch = "row_pitch_m" in params and params["row_pitch_m"] is not None
    has_gcr = "gcr" in params and params["gcr"] is not None
    if has_pitch and has_gcr:
        row_pitch_m = _require_finite_float(
            params["row_pitch_m"], "row_pitch_m", min_val=0.0, strict_min=True
        )
        gcr = _require_finite_float(
            params["gcr"],
            "gcr",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
            strict_max=True,
        )
        implied_gcr = collector_width_m / row_pitch_m
        if abs(implied_gcr - gcr) > 1e-6:
            raise ValueError(
                f"gcr ({gcr}) conflicts with collector_width_m / row_pitch_m ({implied_gcr:.6f})"
            )
    elif has_gcr:
        gcr = _require_finite_float(
            params["gcr"],
            "gcr",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
            strict_max=True,
        )
        row_pitch_m = collector_width_m / gcr
    else:
        row_pitch_m = _require_finite_float(
            params.get("row_pitch_m", DEFAULT_ROW_PITCH_M),
            "row_pitch_m",
            min_val=collector_width_m,
            strict_min=True,
        )
        gcr = collector_width_m / row_pitch_m

    max_tilt_deg = _require_finite_float(
        params.get("max_tilt_deg", DEFAULT_MAX_TILT_DEG),
        "max_tilt_deg",
        min_val=0.0,
        max_val=90.0,
        strict_min=True,
    )
    min_clearance_m = 0.5 * collector_width_m * math.sin(math.radians(max_tilt_deg))
    hub_height_m = _require_finite_float(
        params.get("hub_height_m", DEFAULT_HUB_HEIGHT_M),
        "hub_height_m",
        min_val=min_clearance_m,
        strict_min=True,
    )
    axis_azimuth_deg = (
        _require_finite_float(
            params.get("axis_azimuth_deg", DEFAULT_AXIS_AZIMUTH_DEG),
            "axis_azimuth_deg",
        )
        % 360.0
    )
    albedo = _require_finite_float(
        params.get("albedo", DEFAULT_ALBEDO), "albedo", min_val=0.0, max_val=1.0
    )
    bifaciality = _require_finite_float(
        params.get("bifaciality", DEFAULT_BIFACIALITY),
        "bifaciality",
        min_val=0.0,
        max_val=1.0,
    )
    structural_shading_loss = _require_finite_float(
        params.get("structural_shading_loss", DEFAULT_STRUCTURAL_SHADING_LOSS),
        "structural_shading_loss",
        min_val=0.0,
        max_val=1.0,
        strict_max=True,
    )
    faiman_u0 = _require_finite_float(
        params.get("faiman_u0", DEFAULT_FAIMAN_U0),
        "faiman_u0",
        min_val=0.0,
        strict_min=True,
    )
    faiman_u1 = _require_finite_float(
        params.get("faiman_u1", DEFAULT_FAIMAN_U1), "faiman_u1", min_val=0.0
    )
    dc_capacity_kw = _require_finite_float(
        params.get("dc_capacity_kw", DEFAULT_DC_CAPACITY_KW),
        "dc_capacity_kw",
        min_val=0.0,
        strict_min=True,
    )
    raw_inv = params.get("inverter_ac_kw")
    if raw_inv is None:
        inverter_ac_kw = dc_capacity_kw / DEFAULT_DC_AC_RATIO
    else:
        inverter_ac_kw = _require_finite_float(
            raw_inv, "inverter_ac_kw", min_val=0.0, strict_min=True
        )
    inverter_efficiency = _require_finite_float(
        params.get("inverter_efficiency", DEFAULT_INVERTER_EFFICIENCY),
        "inverter_efficiency",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    temp_coeff_per_c = _require_finite_float(
        params.get("temp_coeff_per_c", DEFAULT_TEMP_COEFF_PER_C),
        "temp_coeff_per_c",
        min_val=-0.02,
        max_val=0.0,
    )
    system_loss_fraction = _require_finite_float(
        params.get("system_loss_fraction", DEFAULT_SYSTEM_LOSS_FRACTION),
        "system_loss_fraction",
        min_val=0.0,
        max_val=1.0,
        strict_max=True,
    )
    self_shadow_height_factor = 1.0 / math.hypot(
        1.0, (2.0 * hub_height_m) / collector_width_m
    )

    return _ArrayGeometryConfig(
        collector_width_m=collector_width_m,
        row_pitch_m=row_pitch_m,
        gcr=gcr,
        hub_height_m=hub_height_m,
        axis_azimuth_deg=axis_azimuth_deg,
        max_tilt_deg=max_tilt_deg,
        albedo=albedo,
        bifaciality=bifaciality,
        structural_shading_loss=structural_shading_loss,
        faiman_u0=faiman_u0,
        faiman_u1=faiman_u1,
        dc_capacity_kw=dc_capacity_kw,
        inverter_ac_kw=inverter_ac_kw,
        inverter_efficiency=inverter_efficiency,
        temp_coeff_per_c=temp_coeff_per_c,
        system_loss_fraction=system_loss_fraction,
        self_shadow_height_factor=self_shadow_height_factor,
    )


def _compute_solar_position(
    latitude_deg: float, day_of_year: float, solar_hour: float
) -> tuple[float, float]:
    """Return ``(solar_elevation_deg, solar_azimuth_deg)`` clockwise from North."""
    lat_rad = math.radians(latitude_deg)
    decl_rad = math.radians(
        23.45 * math.sin(math.radians((360.0 / 365.0) * (284.0 + day_of_year)))
    )
    hour_angle_rad = math.radians(15.0 * (solar_hour - 12.0))

    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    sin_decl = math.sin(decl_rad)
    cos_decl = math.cos(decl_rad)
    sin_ha = math.sin(hour_angle_rad)
    cos_ha = math.cos(hour_angle_rad)

    s_e = -cos_decl * sin_ha
    s_n = cos_lat * sin_decl - sin_lat * cos_decl * cos_ha
    s_u = _clamp(sin_lat * sin_decl + cos_lat * cos_decl * cos_ha, -1.0, 1.0)

    elevation_deg = math.degrees(math.asin(s_u))
    if abs(s_e) <= _EPS and abs(s_n) <= _EPS:
        azimuth_deg = 180.0 if latitude_deg >= 0.0 else 0.0
    else:
        azimuth_deg = math.degrees(math.atan2(s_e, s_n)) % 360.0
    return elevation_deg, azimuth_deg


def _erbs_decompose_ghi(ghi_w_m2: float, sin_alpha: float) -> tuple[float, float]:
    """Decompose GHI into physically consistent ``(dni_w_m2, dhi_w_m2)`` via Erbs."""
    if ghi_w_m2 <= 0.0 or sin_alpha <= 0.0:
        return 0.0, 0.0
    if sin_alpha < 0.02:
        return 0.0, ghi_w_m2
    i0h = DEFAULT_SOLAR_CONSTANT_W_M2 * sin_alpha
    kt = _clamp(ghi_w_m2 / i0h, 0.0, 1.0)
    if kt <= 0.22:
        kd = 1.0 - 0.09 * kt
    elif kt <= 0.80:
        kd = (
            0.9511 - 0.1604 * kt + 4.388 * (kt**2) - 16.638 * (kt**3) + 12.336 * (kt**4)
        )
    else:
        kd = 0.165
    kd = _clamp(kd, 0.0, 1.0)
    dhi_w_m2 = kd * ghi_w_m2
    dni_w_m2 = max(0.0, (ghi_w_m2 - dhi_w_m2) / sin_alpha)
    return dni_w_m2, dhi_w_m2


def _compute_hottel_view_factors(
    gcr: float, tilt_abs_rad: float
) -> tuple[float, float, float]:
    """Compute exact 2D Hottel crossed-string view factors for infinite parallel rows.

    Returns:
        ``(vf_front_to_sky, vf_rear_to_sky, vf_ground_to_sky)`` satisfying
        ``gcr * (vf_front_to_sky + vf_rear_to_sky) + vf_ground_to_sky == 1.0``.
        By upside-down cavity symmetry, ``vf_rear_to_ground == vf_front_to_sky``
        and ``vf_front_to_ground == vf_rear_to_sky``.
    """
    cos_b = math.cos(tilt_abs_rad)
    gcr_sq = gcr * gcr
    d_front = math.sqrt(max(0.0, 1.0 - 2.0 * gcr * cos_b + gcr_sq))
    d_rear = math.sqrt(max(0.0, 1.0 + 2.0 * gcr * cos_b + gcr_sq))
    two_gcr = 2.0 * gcr
    vf_front_to_sky = _clamp((gcr + 1.0 - d_front) / two_gcr, 0.0, 1.0)
    vf_rear_to_sky = _clamp((gcr + 1.0 - d_rear) / two_gcr, 0.0, 1.0)
    vf_ground_to_sky = _clamp(0.5 * (d_front + d_rear) - gcr, 0.0, 1.0)
    return vf_front_to_sky, vf_rear_to_sky, vf_ground_to_sky


def _compute_backtracking_angles(
    theta_t_rad: float, gcr: float, max_tilt_rad: float
) -> tuple[float, float, bool]:
    """Return ``(true_angle_rad, backtracking_angle_rad, backtracking_active)``."""
    true_angle_rad = _clamp(theta_t_rad, -max_tilt_rad, max_tilt_rad)
    cos_t = math.cos(theta_t_rad)
    if cos_t < gcr - _EPS:
        ratio = _clamp(cos_t / gcr, 0.0, 1.0)
        corr = math.acos(ratio)
        if theta_t_rad >= 0.0:
            bt_raw = theta_t_rad - corr
        else:
            bt_raw = theta_t_rad + corr
        bt_angle_rad = _clamp(bt_raw, -max_tilt_rad, max_tilt_rad)
        return true_angle_rad, bt_angle_rad, True
    return true_angle_rad, true_angle_rad, False


def _evaluate_tilt_fast(
    *,
    theta_rad: float,
    theta_t_rad: float,
    sin_alpha: float,
    cos_alpha: float,
    sin_delta_az: float,
    dni_w_m2: float,
    dhi_w_m2: float,
    ambient_temp_c: float,
    wind_speed_m_s: float,
    cfg: _ArrayGeometryConfig,
    vf_tuple: tuple[float, float, float] | None = None,
) -> tuple[float, float, float, float, float, float]:
    """Fast core physics kernel for a single sunlit step & candidate tilt angle.

    Returns:
        ``(p_ac_kw, ground_avg_w_m2, front_poa_w_m2, rear_poa_w_m2, row_shade_frac, g_beam_hor)``
    """
    cos_t = math.cos(theta_t_rad)
    cos_diff = math.cos(theta_t_rad - theta_rad)
    abs_cos_diff = abs(cos_diff)

    if abs_cos_diff <= _EPS or cos_t <= _EPS:
        row_shade = 0.0
        ground_beam_shade = 0.0
    else:
        ratio = (cfg.gcr * abs_cos_diff) / cos_t
        if ratio > 1.0 + _EPS:
            row_shade = 1.0 - (1.0 / ratio)
            ground_beam_shade = 1.0
        else:
            row_shade = 0.0
            ground_beam_shade = _clamp(ratio, 0.0, 1.0)

    if vf_tuple is None:
        vf_front_sky, vf_rear_sky, vf_ground_sky = _compute_hottel_view_factors(
            cfg.gcr, abs(theta_rad)
        )
    else:
        vf_front_sky, vf_rear_sky, vf_ground_sky = vf_tuple

    vf_rear_ground = vf_front_sky
    vf_front_ground = vf_rear_sky

    cos_aoi_front = _clamp(
        cos_alpha * sin_delta_az * math.sin(theta_rad)
        + sin_alpha * math.cos(theta_rad),
        -1.0,
        1.0,
    )
    unshaded_collector = 1.0 - row_shade

    front_beam = dni_w_m2 * max(0.0, cos_aoi_front) * unshaded_collector
    rear_beam = dni_w_m2 * max(0.0, -cos_aoi_front) * unshaded_collector

    front_diff = dhi_w_m2 * vf_front_sky
    rear_diff = dhi_w_m2 * vf_rear_sky

    g_beam_hor = dni_w_m2 * sin_alpha
    ground_diff = dhi_w_m2 * vf_ground_sky
    ground_avg = (1.0 - ground_beam_shade) * g_beam_hor + ground_diff

    front_ground = cfg.albedo * vf_front_ground * ground_avg

    f_self = cfg.self_shadow_height_factor
    rear_unshaded_ground_frac = (1.0 - ground_beam_shade) * (1.0 - f_self)
    rear_ground_seen = rear_unshaded_ground_frac * g_beam_hor + ground_diff * (
        1.0 - (1.0 - vf_ground_sky) * f_self
    )
    rear_ground = cfg.albedo * vf_rear_ground * rear_ground_seen

    front_poa = front_beam + front_diff + front_ground
    rear_poa = (1.0 - cfg.structural_shading_loss) * (
        rear_beam + rear_diff + rear_ground
    )
    g_eff = front_poa + cfg.bifaciality * rear_poa

    cell_temp_c = ambient_temp_c + g_eff / (
        cfg.faiman_u0 + cfg.faiman_u1 * wind_speed_m_s
    )
    temp_factor = max(0.0, 1.0 + cfg.temp_coeff_per_c * (cell_temp_c - 25.0))
    p_dc_kw = (
        cfg.dc_capacity_kw
        * (g_eff / 1000.0)
        * temp_factor
        * (1.0 - cfg.system_loss_fraction)
    )
    p_ac_kw = min(cfg.inverter_ac_kw, cfg.inverter_efficiency * p_dc_kw)

    return p_ac_kw, ground_avg, front_poa, rear_poa, row_shade, g_beam_hor


def _resolve_crop_preset(params: Mapping[str, Any]) -> CropPreset:
    raw_crop = params.get("crop_type", "lettuce")
    if not isinstance(raw_crop, str):
        raise ValueError(f"crop_type must be a string, got {type(raw_crop).__name__}")
    crop_key = raw_crop.strip().lower()

    if crop_key == "custom":
        required_custom = (
            "dli_half_sat_mol_m2_day",
            "dli_optimal_mol_m2_day",
            "dli_photoinhibition_mol_m2_day",
            "photoinhibition_penalty_per_mol",
            "reference_yield_t_ha",
            "crop_price_eur_per_t",
            "baseline_irrigation_m3_ha_yr",
            "water_saving_sensitivity",
        )
        missing = [k for k in required_custom if k not in params or params[k] is None]
        if missing:
            raise ValueError(
                f"custom crop_type requires parameters: {', '.join(missing)}"
            )
        base = CropPreset(
            name="custom",
            shade_tolerance=str(params.get("shade_tolerance", "custom")),
            dli_half_sat_mol_m2_day=_require_finite_float(
                params["dli_half_sat_mol_m2_day"],
                "dli_half_sat_mol_m2_day",
                min_val=0.0,
                strict_min=True,
            ),
            dli_optimal_mol_m2_day=_require_finite_float(
                params["dli_optimal_mol_m2_day"],
                "dli_optimal_mol_m2_day",
                min_val=0.0,
                strict_min=True,
            ),
            dli_photoinhibition_mol_m2_day=_require_finite_float(
                params["dli_photoinhibition_mol_m2_day"],
                "dli_photoinhibition_mol_m2_day",
                min_val=0.0,
                strict_min=True,
            ),
            photoinhibition_penalty_per_mol=_require_finite_float(
                params["photoinhibition_penalty_per_mol"],
                "photoinhibition_penalty_per_mol",
                min_val=0.0,
            ),
            reference_yield_t_ha=_require_finite_float(
                params["reference_yield_t_ha"],
                "reference_yield_t_ha",
                min_val=0.0,
                strict_min=True,
            ),
            crop_price_eur_per_t=_require_finite_float(
                params["crop_price_eur_per_t"], "crop_price_eur_per_t", min_val=0.0
            ),
            baseline_irrigation_m3_ha_yr=_require_finite_float(
                params["baseline_irrigation_m3_ha_yr"],
                "baseline_irrigation_m3_ha_yr",
                min_val=0.0,
            ),
            water_saving_sensitivity=_require_finite_float(
                params["water_saving_sensitivity"],
                "water_saving_sensitivity",
                min_val=0.0,
                max_val=1.0,
            ),
        )
        return base

    if crop_key not in CROP_PRESETS:
        valid = ", ".join(sorted([*CROP_PRESETS.keys(), "custom"]))
        raise ValueError(f"Unknown crop_type {raw_crop!r}; expected one of: {valid}")

    preset = CROP_PRESETS[crop_key]
    return CropPreset(
        name=preset.name,
        shade_tolerance=str(params.get("shade_tolerance", preset.shade_tolerance)),
        dli_half_sat_mol_m2_day=_require_finite_float(
            params.get("dli_half_sat_mol_m2_day", preset.dli_half_sat_mol_m2_day),
            "dli_half_sat_mol_m2_day",
            min_val=0.0,
            strict_min=True,
        ),
        dli_optimal_mol_m2_day=_require_finite_float(
            params.get("dli_optimal_mol_m2_day", preset.dli_optimal_mol_m2_day),
            "dli_optimal_mol_m2_day",
            min_val=0.0,
            strict_min=True,
        ),
        dli_photoinhibition_mol_m2_day=_require_finite_float(
            params.get(
                "dli_photoinhibition_mol_m2_day", preset.dli_photoinhibition_mol_m2_day
            ),
            "dli_photoinhibition_mol_m2_day",
            min_val=0.0,
            strict_min=True,
        ),
        photoinhibition_penalty_per_mol=_require_finite_float(
            params.get(
                "photoinhibition_penalty_per_mol",
                preset.photoinhibition_penalty_per_mol,
            ),
            "photoinhibition_penalty_per_mol",
            min_val=0.0,
        ),
        reference_yield_t_ha=_require_finite_float(
            params.get("reference_yield_t_ha", preset.reference_yield_t_ha),
            "reference_yield_t_ha",
            min_val=0.0,
            strict_min=True,
        ),
        crop_price_eur_per_t=_require_finite_float(
            params.get("crop_price_eur_per_t", preset.crop_price_eur_per_t),
            "crop_price_eur_per_t",
            min_val=0.0,
        ),
        baseline_irrigation_m3_ha_yr=_require_finite_float(
            params.get(
                "baseline_irrigation_m3_ha_yr", preset.baseline_irrigation_m3_ha_yr
            ),
            "baseline_irrigation_m3_ha_yr",
            min_val=0.0,
        ),
        water_saving_sensitivity=_require_finite_float(
            params.get("water_saving_sensitivity", preset.water_saving_sensitivity),
            "water_saving_sensitivity",
            min_val=0.0,
            max_val=1.0,
        ),
    )


def _daily_crop_productivity(dli: float, crop: CropPreset) -> float:
    """Michaelis-Menten assimilation with excess-light photoinhibition/heat stress."""
    if dli <= 0.0:
        return 0.0
    mm = dli / (dli + crop.dli_half_sat_mol_m2_day)
    excess = dli - crop.dli_photoinhibition_mol_m2_day
    if excess > 0.0 and crop.photoinhibition_penalty_per_mol > 0.0:
        loss = min(
            _MAX_PHOTOINHIBITION_LOSS, excess * crop.photoinhibition_penalty_per_mol
        )
        return mm * (1.0 - loss)
    return mm


def _assign_day_indices(num_steps: int, dt_hours: float) -> tuple[list[int], int]:
    day_indices = [int((idx * dt_hours + _EPS) // 24.0) for idx in range(num_steps)]
    num_days = day_indices[-1] + 1 if day_indices else 0
    return day_indices, num_days


# ---------------------------------------------------------------------------
# Public API 1: Bifacial PV & View-Factor Irradiance
# ---------------------------------------------------------------------------
def compute_bifacial_agrivoltaic_irradiance(
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute solar geometry, backtracking tilt, bifacial POA, ground PAR, and AC power.

    Args:
        params: Input dictionary containing solar position (either
            ``solar_elevation_deg`` + ``solar_azimuth_deg``, or ``latitude_deg`` +
            ``day_of_year`` + ``solar_hour``), irradiance (either ``dni_w_m2`` +
            ``dhi_w_m2``, or ``ghi_w_m2``), array geometry, tracking mode, and
            electrical/thermal parameters.

    Returns:
        Dictionary with solar angles, backtracking state, view factors, front/rear
        bifacial irradiances (W/m^2), ground shaded/unshaded/average irradiance
        (W/m^2), cell temperature (degC), and DC/AC power (kW).
    """
    p = _require_mapping(params, "params")
    cfg = _parse_array_config(p)

    # Resolve solar position
    has_direct_sun = (
        "solar_elevation_deg" in p
        and p["solar_elevation_deg"] is not None
        and "solar_azimuth_deg" in p
        and p["solar_azimuth_deg"] is not None
    )
    has_astro_sun = (
        "latitude_deg" in p
        and p["latitude_deg"] is not None
        and "day_of_year" in p
        and p["day_of_year"] is not None
        and "solar_hour" in p
        and p["solar_hour"] is not None
    )
    if has_direct_sun:
        elevation_deg = _require_finite_float(
            p["solar_elevation_deg"],
            "solar_elevation_deg",
            min_val=-90.0,
            max_val=90.0,
        )
        azimuth_deg = (
            _require_finite_float(p["solar_azimuth_deg"], "solar_azimuth_deg") % 360.0
        )
    elif has_astro_sun:
        latitude_deg = _require_finite_float(
            p["latitude_deg"], "latitude_deg", min_val=-90.0, max_val=90.0
        )
        day_of_year = _require_finite_float(
            p["day_of_year"], "day_of_year", min_val=1.0, max_val=366.0
        )
        solar_hour = _require_finite_float(
            p["solar_hour"], "solar_hour", min_val=0.0, max_val=24.0
        )
        elevation_deg, azimuth_deg = _compute_solar_position(
            latitude_deg, day_of_year, solar_hour
        )
    else:
        raise ValueError(
            "Provide either (solar_elevation_deg, solar_azimuth_deg) or "
            "(latitude_deg, day_of_year, solar_hour)"
        )

    zenith_deg = 90.0 - elevation_deg
    is_daytime = elevation_deg > 0.0
    alpha_rad = math.radians(max(0.0, elevation_deg))
    sin_alpha = math.sin(alpha_rad)
    cos_alpha = math.cos(alpha_rad)

    # Resolve irradiance
    has_dni_dhi = (
        "dni_w_m2" in p
        and p["dni_w_m2"] is not None
        and "dhi_w_m2" in p
        and p["dhi_w_m2"] is not None
    )
    has_ghi = "ghi_w_m2" in p and p["ghi_w_m2"] is not None
    if has_dni_dhi:
        raw_dni = _require_finite_float(p["dni_w_m2"], "dni_w_m2", min_val=0.0)
        raw_dhi = _require_finite_float(p["dhi_w_m2"], "dhi_w_m2", min_val=0.0)
        if is_daytime:
            dni_w_m2 = raw_dni
            dhi_w_m2 = raw_dhi
            ghi_w_m2 = dni_w_m2 * sin_alpha + dhi_w_m2
        else:
            dni_w_m2 = 0.0
            dhi_w_m2 = 0.0
            ghi_w_m2 = 0.0
    elif has_ghi:
        raw_ghi = _require_finite_float(p["ghi_w_m2"], "ghi_w_m2", min_val=0.0)
        if is_daytime:
            ghi_w_m2 = raw_ghi
            dni_w_m2, dhi_w_m2 = _erbs_decompose_ghi(ghi_w_m2, sin_alpha)
        else:
            ghi_w_m2 = 0.0
            dni_w_m2 = 0.0
            dhi_w_m2 = 0.0
    else:
        raise ValueError("Provide either (dni_w_m2, dhi_w_m2) or ghi_w_m2")

    # Tracking mode
    raw_mode = p.get("tracking_mode", "backtracking")
    if not isinstance(raw_mode, str) or raw_mode not in _VALID_TRACKING_MODES:
        raise ValueError(
            f"tracking_mode must be one of {sorted(_VALID_TRACKING_MODES)}, got {raw_mode!r}"
        )
    tracking_mode = raw_mode

    effective_axis_az_deg = cfg.axis_azimuth_deg
    if tracking_mode == "fixed_tilt":
        fixed_tilt_deg = _require_finite_float(
            p.get("fixed_tilt_deg", DEFAULT_FIXED_TILT_DEG),
            "fixed_tilt_deg",
            min_val=-90.0,
            max_val=90.0,
        )
        raw_fixed_az = p.get("fixed_azimuth_deg")
        if raw_fixed_az is not None:
            fixed_az_deg = (
                _require_finite_float(raw_fixed_az, "fixed_azimuth_deg") % 360.0
            )
            effective_axis_az_deg = (fixed_az_deg - 90.0) % 360.0
            if fixed_tilt_deg < 0.0:
                raise ValueError(
                    "fixed_tilt_deg must be >= 0 when fixed_azimuth_deg is specified"
                )
    elif tracking_mode == "explicit_angle":
        if "tracker_angle_deg" not in p or p["tracker_angle_deg"] is None:
            raise ValueError(
                "tracker_angle_deg is required when tracking_mode='explicit_angle'"
            )
        explicit_angle_deg = _require_finite_float(
            p["tracker_angle_deg"],
            "tracker_angle_deg",
            min_val=-90.0,
            max_val=90.0,
        )

    ambient_temp_c = _require_finite_float(
        p.get("ambient_temp_c", DEFAULT_AMBIENT_TEMP_C),
        "ambient_temp_c",
        min_val=-60.0,
        max_val=70.0,
    )
    wind_speed_m_s = _require_finite_float(
        p.get("wind_speed_m_s", DEFAULT_WIND_SPEED_M_S),
        "wind_speed_m_s",
        min_val=0.0,
    )

    max_tilt_rad = math.radians(cfg.max_tilt_deg)
    delta_az_rad = math.radians(azimuth_deg - effective_axis_az_deg)
    sin_delta_az = math.sin(delta_az_rad)

    if is_daytime:
        theta_t_rad = math.atan2(cos_alpha * sin_delta_az, sin_alpha)
        true_rad, bt_rad, bt_active = _compute_backtracking_angles(
            theta_t_rad, cfg.gcr, max_tilt_rad
        )
    else:
        theta_t_rad = 0.0
        true_rad = 0.0
        bt_rad = 0.0
        bt_active = False

    if tracking_mode == "backtracking":
        theta_rad = bt_rad
    elif tracking_mode == "true_tracking":
        theta_rad = true_rad
    elif tracking_mode == "fixed_tilt":
        theta_rad = math.radians(fixed_tilt_deg)
    else:
        theta_rad = math.radians(explicit_angle_deg)

    vf_front_sky, vf_rear_sky, vf_ground_sky = _compute_hottel_view_factors(
        cfg.gcr, abs(theta_rad)
    )
    vf_rear_ground = vf_front_sky
    vf_front_ground = vf_rear_sky

    if not is_daytime:
        return {
            "solar_elevation_deg": elevation_deg,
            "solar_zenith_deg": zenith_deg,
            "solar_azimuth_deg": azimuth_deg,
            "transverse_profile_angle_deg": 0.0,
            "is_daytime": False,
            "tracking_mode": tracking_mode,
            "true_tracking_angle_deg": 0.0,
            "backtracking_angle_deg": 0.0,
            "tracker_angle_deg": math.degrees(theta_rad),
            "backtracking_active": False,
            "aoi_front_deg": 90.0,
            "gcr": cfg.gcr,
            "row_self_shading_fraction": 0.0,
            "ground_beam_shadow_fraction": 0.0,
            "vf_front_to_sky": vf_front_sky,
            "vf_front_to_ground": vf_front_ground,
            "vf_rear_to_sky": vf_rear_sky,
            "vf_rear_to_ground": vf_rear_ground,
            "vf_ground_to_sky": vf_ground_sky,
            "self_shadow_height_factor": cfg.self_shadow_height_factor,
            "ghi_w_m2": 0.0,
            "dni_w_m2": 0.0,
            "dhi_w_m2": 0.0,
            "front_beam_w_m2": 0.0,
            "front_diffuse_w_m2": 0.0,
            "front_ground_reflected_w_m2": 0.0,
            "front_poa_w_m2": 0.0,
            "rear_beam_w_m2": 0.0,
            "rear_diffuse_w_m2": 0.0,
            "rear_ground_reflected_w_m2": 0.0,
            "rear_poa_w_m2": 0.0,
            "effective_bifacial_irradiance_w_m2": 0.0,
            "bifacial_gain_ratio": 0.0,
            "ground_irradiance_shaded_w_m2": 0.0,
            "ground_irradiance_unshaded_w_m2": 0.0,
            "ground_irradiance_avg_w_m2": 0.0,
            "array_intercepted_w_m2": 0.0,
            "ground_transmission_ratio": 0.0,
            "cell_temp_c": ambient_temp_c,
            "p_dc_kw": 0.0,
            "p_ac_kw": 0.0,
            "clipped_ac_kw": 0.0,
        }

    # Detailed sunlit decomposition
    cos_t = math.cos(theta_t_rad)
    cos_diff = math.cos(theta_t_rad - theta_rad)
    abs_cos_diff = abs(cos_diff)
    if abs_cos_diff <= _EPS or cos_t <= _EPS:
        row_shade = 0.0
        ground_beam_shade = 0.0
    else:
        ratio = (cfg.gcr * abs_cos_diff) / cos_t
        if ratio > 1.0 + _EPS:
            row_shade = 1.0 - (1.0 / ratio)
            ground_beam_shade = 1.0
        else:
            row_shade = 0.0
            ground_beam_shade = _clamp(ratio, 0.0, 1.0)

    cos_aoi_front = _clamp(
        cos_alpha * sin_delta_az * math.sin(theta_rad)
        + sin_alpha * math.cos(theta_rad),
        -1.0,
        1.0,
    )
    aoi_front_deg = math.degrees(math.acos(cos_aoi_front))
    unshaded_collector = 1.0 - row_shade

    front_beam = dni_w_m2 * max(0.0, cos_aoi_front) * unshaded_collector
    rear_beam = dni_w_m2 * max(0.0, -cos_aoi_front) * unshaded_collector
    front_diff = dhi_w_m2 * vf_front_sky
    rear_diff = dhi_w_m2 * vf_rear_sky

    g_beam_hor = dni_w_m2 * sin_alpha
    ground_diff = dhi_w_m2 * vf_ground_sky
    ground_shaded = ground_diff
    ground_unshaded = g_beam_hor + ground_diff
    ground_avg = (1.0 - ground_beam_shade) * g_beam_hor + ground_diff

    front_ground = cfg.albedo * vf_front_ground * ground_avg
    f_self = cfg.self_shadow_height_factor
    rear_unshaded_ground_frac = (1.0 - ground_beam_shade) * (1.0 - f_self)
    rear_ground_seen = rear_unshaded_ground_frac * g_beam_hor + ground_diff * (
        1.0 - (1.0 - vf_ground_sky) * f_self
    )
    rear_ground = cfg.albedo * vf_rear_ground * rear_ground_seen

    front_poa = math.fsum((front_beam, front_diff, front_ground))
    rear_poa = (1.0 - cfg.structural_shading_loss) * math.fsum(
        (rear_beam, rear_diff, rear_ground)
    )
    g_eff = front_poa + cfg.bifaciality * rear_poa
    bifacial_gain_ratio = (
        (cfg.bifaciality * rear_poa) / front_poa if front_poa > _EPS else 0.0
    )

    array_intercepted = cfg.gcr * math.fsum(
        (front_beam, rear_beam, front_diff, rear_diff)
    )
    ground_transmission_ratio = ground_avg / ghi_w_m2 if ghi_w_m2 > _EPS else 0.0

    cell_temp_c = ambient_temp_c + g_eff / (
        cfg.faiman_u0 + cfg.faiman_u1 * wind_speed_m_s
    )
    temp_factor = max(0.0, 1.0 + cfg.temp_coeff_per_c * (cell_temp_c - 25.0))
    p_dc_kw = (
        cfg.dc_capacity_kw
        * (g_eff / 1000.0)
        * temp_factor
        * (1.0 - cfg.system_loss_fraction)
    )
    raw_ac_kw = cfg.inverter_efficiency * p_dc_kw
    p_ac_kw = min(cfg.inverter_ac_kw, raw_ac_kw)
    clipped_ac_kw = max(0.0, raw_ac_kw - p_ac_kw)

    return {
        "solar_elevation_deg": elevation_deg,
        "solar_zenith_deg": zenith_deg,
        "solar_azimuth_deg": azimuth_deg,
        "transverse_profile_angle_deg": math.degrees(theta_t_rad),
        "is_daytime": True,
        "tracking_mode": tracking_mode,
        "true_tracking_angle_deg": math.degrees(true_rad),
        "backtracking_angle_deg": math.degrees(bt_rad),
        "tracker_angle_deg": math.degrees(theta_rad),
        "backtracking_active": bt_active,
        "aoi_front_deg": aoi_front_deg,
        "gcr": cfg.gcr,
        "row_self_shading_fraction": row_shade,
        "ground_beam_shadow_fraction": ground_beam_shade,
        "vf_front_to_sky": vf_front_sky,
        "vf_front_to_ground": vf_front_ground,
        "vf_rear_to_sky": vf_rear_sky,
        "vf_rear_to_ground": vf_rear_ground,
        "vf_ground_to_sky": vf_ground_sky,
        "self_shadow_height_factor": f_self,
        "ghi_w_m2": ghi_w_m2,
        "dni_w_m2": dni_w_m2,
        "dhi_w_m2": dhi_w_m2,
        "front_beam_w_m2": front_beam,
        "front_diffuse_w_m2": front_diff,
        "front_ground_reflected_w_m2": front_ground,
        "front_poa_w_m2": front_poa,
        "rear_beam_w_m2": rear_beam,
        "rear_diffuse_w_m2": rear_diff,
        "rear_ground_reflected_w_m2": rear_ground,
        "rear_poa_w_m2": rear_poa,
        "effective_bifacial_irradiance_w_m2": g_eff,
        "bifacial_gain_ratio": bifacial_gain_ratio,
        "ground_irradiance_shaded_w_m2": ground_shaded,
        "ground_irradiance_unshaded_w_m2": ground_unshaded,
        "ground_irradiance_avg_w_m2": ground_avg,
        "array_intercepted_w_m2": array_intercepted,
        "ground_transmission_ratio": ground_transmission_ratio,
        "cell_temp_c": cell_temp_c,
        "p_dc_kw": p_dc_kw,
        "p_ac_kw": p_ac_kw,
        "clipped_ac_kw": clipped_ac_kw,
    }


# ---------------------------------------------------------------------------
# Public API 2: Crop PAR / DLI Microclimate & DIN SPEC 91434 Compliance
# ---------------------------------------------------------------------------
def evaluate_crop_microclimate(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate crop PAR/PPFD/DLI, light-response yield, ET water savings, DIN 91434, and LER.

    Args:
        params: Input dictionary with ``ground_irradiance_w_m2``,
            ``reference_ghi_w_m2``, ``dt_hours``, ``crop_type`` (or custom crop
            fields), ``land_area_ha``, ``water_price_eur_per_m3``, optional
            ``pv_energy_kwh`` and ``pv_reference_energy_kwh`` for LER.

    Returns:
        Dictionary with PPFD/DLI statistics, crop yield ratio and revenue,
        evapotranspiration water savings, DIN SPEC 91434 compliance flags, and
        Land Equivalent Ratio (LER).
    """
    p = _require_mapping(params, "params")
    ground_irrad = _require_float_sequence(
        p.get("ground_irradiance_w_m2"), "ground_irradiance_w_m2", min_val=0.0
    )
    ref_ghi = _require_float_sequence(
        p.get("reference_ghi_w_m2"), "reference_ghi_w_m2", min_val=0.0
    )
    if len(ground_irrad) != len(ref_ghi):
        raise ValueError(
            f"ground_irradiance_w_m2 length ({len(ground_irrad)}) must match "
            f"reference_ghi_w_m2 length ({len(ref_ghi)})"
        )
    num_steps = len(ground_irrad)
    dt_hours = _require_finite_float(
        p.get("dt_hours", 1.0),
        "dt_hours",
        min_val=0.0,
        max_val=24.0,
        strict_min=True,
    )
    crop = _resolve_crop_preset(p)
    land_area_ha = _require_finite_float(
        p.get("land_area_ha", DEFAULT_LAND_AREA_HA),
        "land_area_ha",
        min_val=0.0,
        strict_min=True,
    )
    par_conv = _require_finite_float(
        p.get("par_conversion_umol_per_j", DEFAULT_PAR_CONVERSION_UMOL_PER_J),
        "par_conversion_umol_per_j",
        min_val=0.0,
        strict_min=True,
    )
    water_price = _require_finite_float(
        p.get("water_price_eur_per_m3", DEFAULT_WATER_PRICE_EUR_PER_M3),
        "water_price_eur_per_m3",
        min_val=0.0,
    )
    min_yield_ratio = _require_finite_float(
        p.get("min_crop_yield_ratio", DIN_SPEC_91434_MIN_YIELD_RATIO),
        "min_crop_yield_ratio",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    max_yield_ratio = _require_finite_float(
        p.get("max_crop_yield_ratio", DEFAULT_MAX_CROP_YIELD_RATIO),
        "max_crop_yield_ratio",
        min_val=1.0,
    )
    horizon_hours = num_steps * dt_hours
    raw_hf = p.get("horizon_fraction")
    if raw_hf is None:
        horizon_fraction = horizon_hours / _HOURS_PER_YEAR
    else:
        horizon_fraction = _require_finite_float(
            raw_hf, "horizon_fraction", min_val=0.0, strict_min=True
        )

    pv_energy_raw = p.get("pv_energy_kwh")
    pv_ref_raw = p.get("pv_reference_energy_kwh")
    pv_yield_ratio: float | None = None
    land_equivalent_ratio: float | None = None
    ler_compliant: bool | None = None
    if pv_energy_raw is not None or pv_ref_raw is not None:
        if pv_energy_raw is None or pv_ref_raw is None:
            raise ValueError(
                "Provide both pv_energy_kwh and pv_reference_energy_kwh to compute LER"
            )
        pv_energy_kwh = _require_finite_float(
            pv_energy_raw, "pv_energy_kwh", min_val=0.0
        )
        pv_ref_kwh = _require_finite_float(
            pv_ref_raw,
            "pv_reference_energy_kwh",
            min_val=0.0,
            strict_min=True,
        )
        pv_yield_ratio = pv_energy_kwh / pv_ref_kwh

    day_indices, num_days = _assign_day_indices(num_steps, dt_hours)
    step_dli_factor = par_conv * dt_hours * _PPFD_TO_DLI_PER_HOUR

    day_buckets_agri: list[list[float]] = [[] for _ in range(num_days)]
    day_buckets_ref: list[list[float]] = [[] for _ in range(num_days)]
    peak_ground_ppfd = 0.0

    for idx in range(num_steps):
        g_a = ground_irrad[idx]
        g_r = ref_ghi[idx]
        if g_a > g_r + 1e-6:
            raise ValueError(
                f"ground_irradiance_w_m2[{idx}] ({g_a}) cannot exceed "
                f"reference_ghi_w_m2[{idx}] ({g_r})"
            )
        ppfd_a = g_a * par_conv
        if ppfd_a > peak_ground_ppfd:
            peak_ground_ppfd = ppfd_a
        d_idx = day_indices[idx]
        day_buckets_agri[d_idx].append(g_a * step_dli_factor)
        day_buckets_ref[d_idx].append(g_r * step_dli_factor)

    daily_dli_agri = [math.fsum(bucket) for bucket in day_buckets_agri]
    daily_dli_ref = [math.fsum(bucket) for bucket in day_buckets_ref]

    total_ground_irrad = math.fsum(ground_irrad)
    total_ref_ghi = math.fsum(ref_ghi)
    mean_ground_ppfd = (total_ground_irrad / num_steps) * par_conv
    mean_ref_ppfd = (total_ref_ghi / num_steps) * par_conv
    mean_dli_agri = math.fsum(daily_dli_agri) / num_days
    mean_dli_ref = math.fsum(daily_dli_ref) / num_days

    if total_ref_ghi > _EPS:
        par_transmission_ratio = _clamp(total_ground_irrad / total_ref_ghi, 0.0, 1.0)
    else:
        par_transmission_ratio = 1.0
    mean_shade_fraction = 1.0 - par_transmission_ratio

    prod_agri_sum = math.fsum(
        _daily_crop_productivity(dli, crop) for dli in daily_dli_agri
    )
    prod_ref_sum = math.fsum(
        _daily_crop_productivity(dli, crop) for dli in daily_dli_ref
    )
    if prod_ref_sum > _EPS:
        crop_yield_ratio = _clamp(prod_agri_sum / prod_ref_sum, 0.0, max_yield_ratio)
    else:
        crop_yield_ratio = 0.0

    ref_crop_yield_t = crop.reference_yield_t_ha * land_area_ha * horizon_fraction
    agri_crop_yield_t = ref_crop_yield_t * crop_yield_ratio
    ref_crop_revenue_eur = ref_crop_yield_t * crop.crop_price_eur_per_t
    crop_revenue_eur = agri_crop_yield_t * crop.crop_price_eur_per_t

    et_reduction_fraction = min(
        _MAX_ET_REDUCTION_FRACTION,
        crop.water_saving_sensitivity * mean_shade_fraction,
    )
    water_saved_m3_per_ha = (
        crop.baseline_irrigation_m3_ha_yr * horizon_fraction * et_reduction_fraction
    )
    water_saved_m3 = water_saved_m3_per_ha * land_area_ha
    water_savings_eur_per_ha = water_saved_m3_per_ha * water_price
    water_savings_eur = water_saved_m3 * water_price

    din_compliant = crop_yield_ratio >= min_yield_ratio - _EPS
    crop_yield_deficit_ratio = max(0.0, min_yield_ratio - crop_yield_ratio)

    if pv_yield_ratio is not None:
        land_equivalent_ratio = crop_yield_ratio + pv_yield_ratio
        ler_compliant = land_equivalent_ratio >= 1.0 - _EPS

    return {
        "crop_type": crop.name,
        "shade_tolerance": crop.shade_tolerance,
        "num_steps": num_steps,
        "num_days": num_days,
        "dt_hours": dt_hours,
        "horizon_fraction": horizon_fraction,
        "mean_ground_ppfd_umol_m2_s": mean_ground_ppfd,
        "mean_reference_ppfd_umol_m2_s": mean_ref_ppfd,
        "peak_ground_ppfd_umol_m2_s": peak_ground_ppfd,
        "daily_dli_agri_mol_m2_day": daily_dli_agri,
        "daily_dli_reference_mol_m2_day": daily_dli_ref,
        "mean_dli_agri_mol_m2_day": mean_dli_agri,
        "mean_dli_reference_mol_m2_day": mean_dli_ref,
        "par_transmission_ratio": par_transmission_ratio,
        "mean_shade_fraction": mean_shade_fraction,
        "crop_yield_ratio": crop_yield_ratio,
        "reference_crop_yield_t": ref_crop_yield_t,
        "agrivoltaic_crop_yield_t": agri_crop_yield_t,
        "reference_crop_revenue_eur": ref_crop_revenue_eur,
        "crop_revenue_eur": crop_revenue_eur,
        "et_reduction_fraction": et_reduction_fraction,
        "water_saved_m3": water_saved_m3,
        "water_saved_m3_per_ha": water_saved_m3_per_ha,
        "water_savings_eur": water_savings_eur,
        "water_savings_eur_per_ha": water_savings_eur_per_ha,
        "din_spec_91434_min_yield_ratio": min_yield_ratio,
        "din_spec_91434_compliant": din_compliant,
        "crop_yield_deficit_ratio": crop_yield_deficit_ratio,
        "pv_yield_ratio": pv_yield_ratio,
        "land_equivalent_ratio": land_equivalent_ratio,
        "ler_compliant": ler_compliant,
    }


# ---------------------------------------------------------------------------
# Public API 3: Crop-Aware Dynamic Tracker Tilt Co-Optimization
# ---------------------------------------------------------------------------
def _build_uniform_tilt_grid(
    max_tilt_deg: float, tilt_step_deg: float, fixed_tilt_deg: float | None
) -> list[float]:
    angles: set[float] = {0.0, -max_tilt_deg, max_tilt_deg}
    steps = int(math.floor(max_tilt_deg / tilt_step_deg + _EPS))
    for k in range(1, steps + 1):
        val = round(k * tilt_step_deg, 6)
        if val < max_tilt_deg:
            angles.add(val)
            angles.add(-val)
    if (
        fixed_tilt_deg is not None
        and -max_tilt_deg - _EPS <= fixed_tilt_deg <= max_tilt_deg + _EPS
    ):
        angles.add(_clamp(fixed_tilt_deg, -max_tilt_deg, max_tilt_deg))
    return sorted(angles)


def _compute_dual_harvest_objective(
    *,
    pv_revenue_eur: float,
    prod_agri_sum: float,
    prod_ref_sum: float,
    total_ground_irrad: float,
    total_ref_ghi: float,
    ref_crop_revenue_eur: float,
    max_yield_ratio: float,
    min_yield_ratio: float,
    din_penalty_eur: float,
    water_sensitivity: float,
    water_base_eur: float,
) -> float:
    if prod_ref_sum > _EPS:
        crop_ratio = _clamp(prod_agri_sum / prod_ref_sum, 0.0, max_yield_ratio)
    else:
        crop_ratio = 0.0
    crop_rev = ref_crop_revenue_eur * crop_ratio
    if total_ref_ghi > _EPS:
        shade_frac = 1.0 - _clamp(total_ground_irrad / total_ref_ghi, 0.0, 1.0)
    else:
        shade_frac = 0.0
    et_red = min(_MAX_ET_REDUCTION_FRACTION, water_sensitivity * shade_frac)
    water_rev = water_base_eur * et_red
    if crop_ratio < min_yield_ratio:
        din_pen = din_penalty_eur * ((min_yield_ratio - crop_ratio) / min_yield_ratio)
    else:
        din_pen = 0.0
    return math.fsum((pv_revenue_eur, crop_rev, water_rev, -din_pen))


def _summarize_strategy(
    *,
    strategy_name: str,
    angles_deg: list[float],
    bt_angles_deg: list[float],
    p_ac_list: list[float],
    ground_irrad_list: list[float],
    front_poa_list: list[float],
    rear_poa_list: list[float],
    row_shade_list: list[float],
    is_sunlit: list[bool],
    epex_prices: list[float],
    dt_hours: float,
    bifaciality: float,
    day_indices: list[int],
    num_days: int,
    step_dli_factor: float,
    crop: CropPreset,
    prod_ref_sum: float,
    total_ref_ghi: float,
    ref_crop_revenue_eur: float,
    min_yield_ratio: float,
    max_yield_ratio: float,
    din_penalty_eur: float,
    water_base_m3: float,
    water_price: float,
    pv_ref_energy_kwh: float,
    include_timeseries: bool,
) -> dict[str, Any]:
    num_steps = len(p_ac_list)
    pv_energy_kwh = math.fsum(p * dt_hours for p in p_ac_list)
    pv_rev_terms = [
        p_ac_list[i] * dt_hours * (epex_prices[i] / 1000.0) for i in range(num_steps)
    ]
    pv_revenue_eur = math.fsum(pv_rev_terms)
    pv_neg_revenue_eur = math.fsum(
        pv_rev_terms[i] for i in range(num_steps) if epex_prices[i] < 0.0
    )

    front_sum = math.fsum(front_poa_list)
    rear_eff_sum = bifaciality * math.fsum(rear_poa_list)
    bifacial_gain_ratio = rear_eff_sum / front_sum if front_sum > _EPS else 0.0

    sunlit_count = 0
    row_shade_sunlit: list[float] = []
    feathered_neg_steps = 0
    for i in range(num_steps):
        if is_sunlit[i]:
            sunlit_count += 1
            row_shade_sunlit.append(row_shade_list[i])
            if epex_prices[i] < 0.0 and abs(angles_deg[i] - bt_angles_deg[i]) > 1.0:
                feathered_neg_steps += 1
    mean_row_shade = (
        math.fsum(row_shade_sunlit) / sunlit_count if sunlit_count > 0 else 0.0
    )

    day_dli_buckets: list[list[float]] = [[] for _ in range(num_days)]
    for i in range(num_steps):
        day_dli_buckets[day_indices[i]].append(ground_irrad_list[i] * step_dli_factor)
    daily_dli = [math.fsum(b) for b in day_dli_buckets]
    mean_dli = math.fsum(daily_dli) / num_days

    prod_agri_sum = math.fsum(_daily_crop_productivity(dli, crop) for dli in daily_dli)
    if prod_ref_sum > _EPS:
        crop_yield_ratio = _clamp(prod_agri_sum / prod_ref_sum, 0.0, max_yield_ratio)
    else:
        crop_yield_ratio = 0.0

    crop_revenue_eur = ref_crop_revenue_eur * crop_yield_ratio
    total_ground_irrad = math.fsum(ground_irrad_list)
    par_transmission_ratio = (
        _clamp(total_ground_irrad / total_ref_ghi, 0.0, 1.0)
        if total_ref_ghi > _EPS
        else 1.0
    )
    shade_frac = 1.0 - par_transmission_ratio
    et_red = min(_MAX_ET_REDUCTION_FRACTION, crop.water_saving_sensitivity * shade_frac)
    water_saved_m3 = water_base_m3 * et_red
    water_savings_eur = water_saved_m3 * water_price

    din_compliant = crop_yield_ratio >= min_yield_ratio - _EPS
    if crop_yield_ratio < min_yield_ratio:
        din_pen_applied = din_penalty_eur * (
            (min_yield_ratio - crop_yield_ratio) / min_yield_ratio
        )
    else:
        din_pen_applied = 0.0

    pv_yield_ratio = (
        pv_energy_kwh / pv_ref_energy_kwh if pv_ref_energy_kwh > _EPS else 0.0
    )
    ler = crop_yield_ratio + pv_yield_ratio
    ler_compliant = ler >= 1.0 - _EPS
    total_value_eur = math.fsum(
        (pv_revenue_eur, crop_revenue_eur, water_savings_eur, -din_pen_applied)
    )

    result: dict[str, Any] = {
        "strategy": strategy_name,
        "pv_energy_kwh": pv_energy_kwh,
        "pv_revenue_eur": pv_revenue_eur,
        "pv_negative_price_revenue_eur": pv_neg_revenue_eur,
        "bifacial_gain_ratio": bifacial_gain_ratio,
        "mean_row_self_shading_fraction": mean_row_shade,
        "pv_yield_ratio": pv_yield_ratio,
        "crop_yield_ratio": crop_yield_ratio,
        "crop_revenue_eur": crop_revenue_eur,
        "water_saved_m3": water_saved_m3,
        "water_savings_eur": water_savings_eur,
        "din_spec_91434_compliant": din_compliant,
        "din_noncompliance_penalty_eur": din_pen_applied,
        "land_equivalent_ratio": ler,
        "ler_compliant": ler_compliant,
        "mean_dli_mol_m2_day": mean_dli,
        "par_transmission_ratio": par_transmission_ratio,
        "total_value_eur": total_value_eur,
        "feathered_negative_price_steps": feathered_neg_steps,
    }
    if include_timeseries:
        result["tracker_angles_deg"] = list(angles_deg)
        result["p_ac_kw"] = list(p_ac_list)
        result["ground_irradiance_w_m2"] = list(ground_irrad_list)
    return result


def calculate_agrivoltaics_co_optimization(
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare fixed-tilt, PV-only backtracking, and crop-aware dynamic tracker co-optimization.

    Args:
        params: Input dictionary with time-series irradiance (``dni_w_m2`` +
            ``dhi_w_m2`` or ``ghi_w_m2``), ``epex_price_eur_per_mwh``, solar
            position (either ``solar_elevation_deg`` + ``solar_azimuth_deg``
            sequences, or ``latitude_deg`` + optional ``start_day_of_year`` /
            ``start_solar_hour``), array geometry, crop parameters, and
            optimization settings.

    Returns:
        Dictionary with ``horizon``, ``reference``, ``strategies``
        (``fixed_tilt_baseline``, ``pv_only_tracking``,
        ``crop_aware_co_optimized``), and ``comparison`` proving dual-harvest
        value dominance and negative-EPEX feathering gains.
    """
    p = _require_mapping(params, "params")
    cfg = _parse_array_config(p)
    crop = _resolve_crop_preset(p)

    epex_prices = _require_float_sequence(
        p.get("epex_price_eur_per_mwh"), "epex_price_eur_per_mwh"
    )
    num_steps = len(epex_prices)
    dt_hours = _require_finite_float(
        p.get("dt_hours", 1.0),
        "dt_hours",
        min_val=0.0,
        max_val=24.0,
        strict_min=True,
    )

    # Resolve solar position series
    has_sun_series = (
        "solar_elevation_deg" in p
        and p["solar_elevation_deg"] is not None
        and "solar_azimuth_deg" in p
        and p["solar_azimuth_deg"] is not None
    )
    has_latitude = "latitude_deg" in p and p["latitude_deg"] is not None
    if has_sun_series:
        elev_series = _require_float_sequence(
            p["solar_elevation_deg"],
            "solar_elevation_deg",
            min_val=-90.0,
            max_val=90.0,
        )
        az_series = [
            az % 360.0
            for az in _require_float_sequence(
                p["solar_azimuth_deg"], "solar_azimuth_deg"
            )
        ]
        if len(elev_series) != num_steps or len(az_series) != num_steps:
            raise ValueError(
                "solar_elevation_deg and solar_azimuth_deg lengths must match epex_price_eur_per_mwh"
            )
    elif has_latitude:
        latitude_deg = _require_finite_float(
            p["latitude_deg"], "latitude_deg", min_val=-90.0, max_val=90.0
        )
        start_doy = _require_finite_float(
            p.get("start_day_of_year", 1.0),
            "start_day_of_year",
            min_val=1.0,
            max_val=366.0,
        )
        start_hour = _require_finite_float(
            p.get("start_solar_hour", 0.0),
            "start_solar_hour",
            min_val=0.0,
            max_val=24.0,
        )
        elev_series = []
        az_series = []
        for idx in range(num_steps):
            elapsed_h = start_hour + idx * dt_hours
            day_offset = math.floor(elapsed_h / 24.0)
            solar_h = elapsed_h - 24.0 * day_offset
            doy = ((start_doy - 1.0 + day_offset) % 365.0) + 1.0
            el, az = _compute_solar_position(latitude_deg, doy, solar_h)
            elev_series.append(el)
            az_series.append(az)
    else:
        raise ValueError(
            "Provide either (solar_elevation_deg, solar_azimuth_deg) series or latitude_deg"
        )

    # Resolve irradiance series
    has_dni_dhi = (
        "dni_w_m2" in p
        and p["dni_w_m2"] is not None
        and "dhi_w_m2" in p
        and p["dhi_w_m2"] is not None
    )
    has_ghi = "ghi_w_m2" in p and p["ghi_w_m2"] is not None
    dni_series: list[float] = []
    dhi_series: list[float] = []
    ghi_series: list[float] = []
    if has_dni_dhi:
        raw_dni_s = _require_float_sequence(p["dni_w_m2"], "dni_w_m2", min_val=0.0)
        raw_dhi_s = _require_float_sequence(p["dhi_w_m2"], "dhi_w_m2", min_val=0.0)
        if len(raw_dni_s) != num_steps or len(raw_dhi_s) != num_steps:
            raise ValueError(
                "dni_w_m2 and dhi_w_m2 lengths must match epex_price_eur_per_mwh"
            )
        for idx in range(num_steps):
            el = elev_series[idx]
            if el > 0.0:
                sa = math.sin(math.radians(el))
                dni_series.append(raw_dni_s[idx])
                dhi_series.append(raw_dhi_s[idx])
                ghi_series.append(raw_dni_s[idx] * sa + raw_dhi_s[idx])
            else:
                dni_series.append(0.0)
                dhi_series.append(0.0)
                ghi_series.append(0.0)
    elif has_ghi:
        raw_ghi_s = _require_float_sequence(p["ghi_w_m2"], "ghi_w_m2", min_val=0.0)
        if len(raw_ghi_s) != num_steps:
            raise ValueError("ghi_w_m2 length must match epex_price_eur_per_mwh")
        for idx in range(num_steps):
            el = elev_series[idx]
            if el > 0.0:
                sa = math.sin(math.radians(el))
                dni_v, dhi_v = _erbs_decompose_ghi(raw_ghi_s[idx], sa)
                dni_series.append(dni_v)
                dhi_series.append(dhi_v)
                ghi_series.append(raw_ghi_s[idx])
            else:
                dni_series.append(0.0)
                dhi_series.append(0.0)
                ghi_series.append(0.0)
    else:
        raise ValueError("Provide either (dni_w_m2, dhi_w_m2) or ghi_w_m2 series")

    temp_series = _resolve_scalar_or_series(
        p,
        "ambient_temp_c",
        DEFAULT_AMBIENT_TEMP_C,
        num_steps,
        min_val=-60.0,
        max_val=70.0,
    )
    wind_series = _resolve_scalar_or_series(
        p, "wind_speed_m_s", DEFAULT_WIND_SPEED_M_S, num_steps, min_val=0.0
    )

    # Site, crop, economic, and solver parameters
    land_area_ha = _require_finite_float(
        p.get("land_area_ha", DEFAULT_LAND_AREA_HA),
        "land_area_ha",
        min_val=0.0,
        strict_min=True,
    )
    par_conv = _require_finite_float(
        p.get("par_conversion_umol_per_j", DEFAULT_PAR_CONVERSION_UMOL_PER_J),
        "par_conversion_umol_per_j",
        min_val=0.0,
        strict_min=True,
    )
    water_price = _require_finite_float(
        p.get("water_price_eur_per_m3", DEFAULT_WATER_PRICE_EUR_PER_M3),
        "water_price_eur_per_m3",
        min_val=0.0,
    )
    min_yield_ratio = _require_finite_float(
        p.get("min_crop_yield_ratio", DIN_SPEC_91434_MIN_YIELD_RATIO),
        "min_crop_yield_ratio",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    max_yield_ratio = _require_finite_float(
        p.get("max_crop_yield_ratio", DEFAULT_MAX_CROP_YIELD_RATIO),
        "max_crop_yield_ratio",
        min_val=1.0,
    )
    horizon_hours = num_steps * dt_hours
    raw_hf = p.get("horizon_fraction")
    if raw_hf is None:
        horizon_fraction = horizon_hours / _HOURS_PER_YEAR
    else:
        horizon_fraction = _require_finite_float(
            raw_hf, "horizon_fraction", min_val=0.0, strict_min=True
        )

    raw_din_pen = p.get("din_noncompliance_penalty_eur")
    if raw_din_pen is None:
        din_penalty_eur = (
            DEFAULT_DIN_PENALTY_EUR_PER_HA_YR * land_area_ha * horizon_fraction
        )
    else:
        din_penalty_eur = _require_finite_float(
            raw_din_pen, "din_noncompliance_penalty_eur", min_val=0.0
        )

    fixed_tilt_deg = _require_finite_float(
        p.get("fixed_tilt_deg", DEFAULT_FIXED_TILT_DEG),
        "fixed_tilt_deg",
        min_val=-90.0,
        max_val=90.0,
    )
    raw_fixed_az = p.get("fixed_tilt_azimuth_deg")
    fixed_tilt_on_tracker_axis = raw_fixed_az is None
    if raw_fixed_az is not None:
        fixed_az_deg = (
            _require_finite_float(raw_fixed_az, "fixed_tilt_azimuth_deg") % 360.0
        )
        fixed_axis_az_deg = (fixed_az_deg - 90.0) % 360.0
        if fixed_tilt_deg < 0.0:
            raise ValueError(
                "fixed_tilt_deg must be >= 0 when fixed_tilt_azimuth_deg is specified"
            )
    else:
        fixed_axis_az_deg = cfg.axis_azimuth_deg
        if abs(fixed_tilt_deg) > cfg.max_tilt_deg + _EPS:
            raise ValueError(
                f"fixed_tilt_deg ({fixed_tilt_deg}) must lie within "
                f"[-max_tilt_deg, +max_tilt_deg] ({cfg.max_tilt_deg}) when on tracker axis"
            )

    ref_pv_gcr = _require_finite_float(
        p.get("reference_pv_gcr", max(DEFAULT_REFERENCE_PV_GCR, cfg.gcr)),
        "reference_pv_gcr",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
        strict_max=True,
    )
    allow_neg_curtailment = _require_bool(
        p.get("allow_negative_price_curtailment", False),
        "allow_negative_price_curtailment",
    )
    tilt_step_deg = _require_finite_float(
        p.get("tilt_step_deg", DEFAULT_TILT_STEP_DEG),
        "tilt_step_deg",
        min_val=0.0,
        max_val=90.0,
        strict_min=True,
    )
    max_coord_sweeps = _require_int(
        p.get("max_coord_sweeps", DEFAULT_MAX_COORD_SWEEPS),
        "max_coord_sweeps",
        min_val=1,
    )
    include_timeseries = _require_bool(
        p.get("include_timeseries", True), "include_timeseries"
    )

    # Day grouping & open-field reference DLI
    day_indices, num_days = _assign_day_indices(num_steps, dt_hours)
    step_dli_factor = par_conv * dt_hours * _PPFD_TO_DLI_PER_HOUR

    ref_dli_buckets: list[list[float]] = [[] for _ in range(num_days)]
    for idx in range(num_steps):
        ref_dli_buckets[day_indices[idx]].append(ghi_series[idx] * step_dli_factor)
    daily_dli_ref = [math.fsum(b) for b in ref_dli_buckets]
    mean_dli_ref = math.fsum(daily_dli_ref) / num_days
    prod_ref_sum = math.fsum(
        _daily_crop_productivity(dli, crop) for dli in daily_dli_ref
    )
    total_ref_ghi = math.fsum(ghi_series)

    ref_crop_yield_t = crop.reference_yield_t_ha * land_area_ha * horizon_fraction
    ref_crop_revenue_eur = ref_crop_yield_t * crop.crop_price_eur_per_t
    water_base_m3 = crop.baseline_irrigation_m3_ha_yr * land_area_ha * horizon_fraction
    water_base_eur = water_base_m3 * water_price

    # Reference PV-only plant on same land area for LER denominator
    ref_pv_scale = ref_pv_gcr / cfg.gcr
    ref_pv_cfg = _ArrayGeometryConfig(
        collector_width_m=cfg.collector_width_m,
        row_pitch_m=cfg.collector_width_m / ref_pv_gcr,
        gcr=ref_pv_gcr,
        hub_height_m=cfg.hub_height_m,
        axis_azimuth_deg=cfg.axis_azimuth_deg,
        max_tilt_deg=cfg.max_tilt_deg,
        albedo=cfg.albedo,
        bifaciality=cfg.bifaciality,
        structural_shading_loss=cfg.structural_shading_loss,
        faiman_u0=cfg.faiman_u0,
        faiman_u1=cfg.faiman_u1,
        dc_capacity_kw=cfg.dc_capacity_kw * ref_pv_scale,
        inverter_ac_kw=cfg.inverter_ac_kw * ref_pv_scale,
        inverter_efficiency=cfg.inverter_efficiency,
        temp_coeff_per_c=cfg.temp_coeff_per_c,
        system_loss_fraction=cfg.system_loss_fraction,
        self_shadow_height_factor=cfg.self_shadow_height_factor,
    )

    # Precompute uniform grid view factors once
    grid_angles_deg = _build_uniform_tilt_grid(
        cfg.max_tilt_deg,
        tilt_step_deg,
        fixed_tilt_deg if fixed_tilt_on_tracker_axis else None,
    )
    grid_angles_rad = [math.radians(a) for a in grid_angles_deg]
    grid_vfs = [_compute_hottel_view_factors(cfg.gcr, abs(r)) for r in grid_angles_rad]
    fixed_rad = math.radians(fixed_tilt_deg)
    fixed_vf = _compute_hottel_view_factors(cfg.gcr, abs(fixed_rad))
    max_tilt_rad = math.radians(cfg.max_tilt_deg)

    # Strategy 1 (fixed_tilt_baseline), Strategy 2 (pv_only_tracking),
    # Reference PV plant, and Candidate table for Strategy 3 (crop_aware_co_optimized)
    is_sunlit: list[bool] = [False] * num_steps
    bt_angles_deg: list[float] = [0.0] * num_steps

    fixed_angles_deg: list[float] = [fixed_tilt_deg] * num_steps
    fixed_p_ac: list[float] = [0.0] * num_steps
    fixed_ground: list[float] = [0.0] * num_steps
    fixed_front: list[float] = [0.0] * num_steps
    fixed_rear: list[float] = [0.0] * num_steps
    fixed_row_shade: list[float] = [0.0] * num_steps

    pv_only_angles_deg: list[float] = [0.0] * num_steps
    pv_only_p_ac: list[float] = [0.0] * num_steps
    pv_only_ground: list[float] = [0.0] * num_steps
    pv_only_front: list[float] = [0.0] * num_steps
    pv_only_rear: list[float] = [0.0] * num_steps
    pv_only_row_shade: list[float] = [0.0] * num_steps

    ref_pv_p_ac: list[float] = [0.0] * num_steps

    # Candidate tuples per sunlit step:
    # (angle_deg, p_ac_eff_kw, pv_rev_eur, ground_avg_w_m2, dli_contrib, front_poa, rear_poa, row_shade)
    sunlit_indices: list[int] = []
    step_candidates: dict[
        int, list[tuple[float, float, float, float, float, float, float, float]]
    ] = {}
    bt_cand_idx_map: dict[int, int] = {}
    fixed_cand_idx_map: dict[int, int] = {}

    neg_price_steps = 0
    for idx in range(num_steps):
        price = epex_prices[idx]
        if price < 0.0:
            neg_price_steps += 1
        el = elev_series[idx]
        if el <= 0.0:
            continue
        is_sunlit[idx] = True
        sunlit_indices.append(idx)

        alpha_rad = math.radians(el)
        sin_alpha = math.sin(alpha_rad)
        cos_alpha = math.cos(alpha_rad)
        az_deg = az_series[idx]
        dni_v = dni_series[idx]
        dhi_v = dhi_series[idx]
        t_amb = temp_series[idx]
        wind_v = wind_series[idx]
        rev_factor = dt_hours * (price / 1000.0)

        # Tracker axis geometry
        sin_delta_az = math.sin(math.radians(az_deg - cfg.axis_azimuth_deg))
        theta_t_rad = math.atan2(cos_alpha * sin_delta_az, sin_alpha)
        _, bt_rad, _ = _compute_backtracking_angles(theta_t_rad, cfg.gcr, max_tilt_rad)
        bt_deg = math.degrees(bt_rad)
        bt_angles_deg[idx] = bt_deg

        # Reference PV-only plant on same land area
        _, ref_bt_rad, _ = _compute_backtracking_angles(
            theta_t_rad, ref_pv_cfg.gcr, max_tilt_rad
        )
        ref_pac, _, _, _, _, _ = _evaluate_tilt_fast(
            theta_rad=ref_bt_rad,
            theta_t_rad=theta_t_rad,
            sin_alpha=sin_alpha,
            cos_alpha=cos_alpha,
            sin_delta_az=sin_delta_az,
            dni_w_m2=dni_v,
            dhi_w_m2=dhi_v,
            ambient_temp_c=t_amb,
            wind_speed_m_s=wind_v,
            cfg=ref_pv_cfg,
        )
        ref_pv_p_ac[idx] = ref_pac

        # Strategy 1: Fixed-tilt baseline
        if fixed_tilt_on_tracker_axis:
            f_sin_daz = sin_delta_az
            f_theta_t = theta_t_rad
        else:
            f_sin_daz = math.sin(math.radians(az_deg - fixed_axis_az_deg))
            f_theta_t = math.atan2(cos_alpha * f_sin_daz, sin_alpha)
        f_pac, f_gnd, f_front, f_rear, f_rsh, _ = _evaluate_tilt_fast(
            theta_rad=fixed_rad,
            theta_t_rad=f_theta_t,
            sin_alpha=sin_alpha,
            cos_alpha=cos_alpha,
            sin_delta_az=f_sin_daz,
            dni_w_m2=dni_v,
            dhi_w_m2=dhi_v,
            ambient_temp_c=t_amb,
            wind_speed_m_s=wind_v,
            cfg=cfg,
            vf_tuple=fixed_vf,
        )
        fixed_p_ac[idx] = f_pac
        fixed_ground[idx] = f_gnd
        fixed_front[idx] = f_front
        fixed_rear[idx] = f_rear
        fixed_row_shade[idx] = f_rsh

        # Strategy 2: PV-only backtracking (ignores negative prices and crop DLI)
        p_pac, p_gnd, p_front, p_rear, p_rsh, _ = _evaluate_tilt_fast(
            theta_rad=bt_rad,
            theta_t_rad=theta_t_rad,
            sin_alpha=sin_alpha,
            cos_alpha=cos_alpha,
            sin_delta_az=sin_delta_az,
            dni_w_m2=dni_v,
            dhi_w_m2=dhi_v,
            ambient_temp_c=t_amb,
            wind_speed_m_s=wind_v,
            cfg=cfg,
        )
        pv_only_angles_deg[idx] = bt_deg
        pv_only_p_ac[idx] = p_pac
        pv_only_ground[idx] = p_gnd
        pv_only_front[idx] = p_front
        pv_only_rear[idx] = p_rear
        pv_only_row_shade[idx] = p_rsh

        # Build candidate tilt set for Strategy 3:
        # 0) exact backtracking candidate (index 0)
        p_pac_eff = 0.0 if (allow_neg_curtailment and price < 0.0) else p_pac
        cands: list[tuple[float, float, float, float, float, float, float, float]] = [
            (
                bt_deg,
                p_pac_eff,
                p_pac_eff * rev_factor,
                p_gnd,
                p_gnd * step_dli_factor,
                p_front,
                p_rear,
                p_rsh,
            )
        ]
        bt_cand_idx_map[idx] = 0

        # Uniform grid candidates (reusing cached view factors)
        for g_idx, g_deg in enumerate(grid_angles_deg):
            if abs(g_deg - bt_deg) <= 1e-5:
                if fixed_tilt_on_tracker_axis and abs(g_deg - fixed_tilt_deg) <= 1e-5:
                    fixed_cand_idx_map[idx] = 0
                continue
            g_rad = grid_angles_rad[g_idx]
            c_pac, c_gnd, c_front, c_rear, c_rsh, _ = _evaluate_tilt_fast(
                theta_rad=g_rad,
                theta_t_rad=theta_t_rad,
                sin_alpha=sin_alpha,
                cos_alpha=cos_alpha,
                sin_delta_az=sin_delta_az,
                dni_w_m2=dni_v,
                dhi_w_m2=dhi_v,
                ambient_temp_c=t_amb,
                wind_speed_m_s=wind_v,
                cfg=cfg,
                vf_tuple=grid_vfs[g_idx],
            )
            c_pac_eff = 0.0 if (allow_neg_curtailment and price < 0.0) else c_pac
            if fixed_tilt_on_tracker_axis and abs(g_deg - fixed_tilt_deg) <= 1e-5:
                fixed_cand_idx_map[idx] = len(cands)
            cands.append(
                (
                    g_deg,
                    c_pac_eff,
                    c_pac_eff * rev_factor,
                    c_gnd,
                    c_gnd * step_dli_factor,
                    c_front,
                    c_rear,
                    c_rsh,
                )
            )

        # Exact knife-edge feathering candidate(s): minimize |cos(theta_T - theta)|
        feather_rad_1 = _clamp(theta_t_rad - 0.5 * math.pi, -max_tilt_rad, max_tilt_rad)
        feather_rad_2 = _clamp(theta_t_rad + 0.5 * math.pi, -max_tilt_rad, max_tilt_rad)
        for f_rad_cand in (feather_rad_1, feather_rad_2):
            f_deg_cand = math.degrees(f_rad_cand)
            if all(abs(f_deg_cand - existing[0]) > 1e-4 for existing in cands):
                c_pac, c_gnd, c_front, c_rear, c_rsh, _ = _evaluate_tilt_fast(
                    theta_rad=f_rad_cand,
                    theta_t_rad=theta_t_rad,
                    sin_alpha=sin_alpha,
                    cos_alpha=cos_alpha,
                    sin_delta_az=sin_delta_az,
                    dni_w_m2=dni_v,
                    dhi_w_m2=dhi_v,
                    ambient_temp_c=t_amb,
                    wind_speed_m_s=wind_v,
                    cfg=cfg,
                )
                c_pac_eff = 0.0 if (allow_neg_curtailment and price < 0.0) else c_pac
                cands.append(
                    (
                        f_deg_cand,
                        c_pac_eff,
                        c_pac_eff * rev_factor,
                        c_gnd,
                        c_gnd * step_dli_factor,
                        c_front,
                        c_rear,
                        c_rsh,
                    )
                )

        step_candidates[idx] = cands

    pv_ref_energy_kwh = math.fsum(p_val * dt_hours for p_val in ref_pv_p_ac)

    # Summarize baselines
    fixed_summary = _summarize_strategy(
        strategy_name="fixed_tilt_baseline",
        angles_deg=fixed_angles_deg,
        bt_angles_deg=bt_angles_deg,
        p_ac_list=fixed_p_ac,
        ground_irrad_list=fixed_ground,
        front_poa_list=fixed_front,
        rear_poa_list=fixed_rear,
        row_shade_list=fixed_row_shade,
        is_sunlit=is_sunlit,
        epex_prices=epex_prices,
        dt_hours=dt_hours,
        bifaciality=cfg.bifaciality,
        day_indices=day_indices,
        num_days=num_days,
        step_dli_factor=step_dli_factor,
        crop=crop,
        prod_ref_sum=prod_ref_sum,
        total_ref_ghi=total_ref_ghi,
        ref_crop_revenue_eur=ref_crop_revenue_eur,
        min_yield_ratio=min_yield_ratio,
        max_yield_ratio=max_yield_ratio,
        din_penalty_eur=din_penalty_eur,
        water_base_m3=water_base_m3,
        water_price=water_price,
        pv_ref_energy_kwh=pv_ref_energy_kwh,
        include_timeseries=include_timeseries,
    )
    pv_only_summary = _summarize_strategy(
        strategy_name="pv_only_tracking",
        angles_deg=pv_only_angles_deg,
        bt_angles_deg=bt_angles_deg,
        p_ac_list=pv_only_p_ac,
        ground_irrad_list=pv_only_ground,
        front_poa_list=pv_only_front,
        rear_poa_list=pv_only_rear,
        row_shade_list=pv_only_row_shade,
        is_sunlit=is_sunlit,
        epex_prices=epex_prices,
        dt_hours=dt_hours,
        bifaciality=cfg.bifaciality,
        day_indices=day_indices,
        num_days=num_days,
        step_dli_factor=step_dli_factor,
        crop=crop,
        prod_ref_sum=prod_ref_sum,
        total_ref_ghi=total_ref_ghi,
        ref_crop_revenue_eur=ref_crop_revenue_eur,
        min_yield_ratio=min_yield_ratio,
        max_yield_ratio=max_yield_ratio,
        din_penalty_eur=din_penalty_eur,
        water_base_m3=water_base_m3,
        water_price=water_price,
        pv_ref_energy_kwh=pv_ref_energy_kwh,
        include_timeseries=include_timeseries,
    )

    # Strategy 3: Exact-objective O(1) coordinate ascent over feasible candidates
    # Start from whichever feasible baseline has strictly higher exact total value
    use_fixed_init = fixed_tilt_on_tracker_axis and float(
        fixed_summary["total_value_eur"]
    ) > float(pv_only_summary["total_value_eur"])
    chosen_idx: dict[int, int] = {}
    for idx in sunlit_indices:
        chosen_idx[idx] = (
            fixed_cand_idx_map[idx] if use_fixed_init else bt_cand_idx_map[idx]
        )

    # Exact initial accumulators via math.fsum
    daily_dli_opt_buckets: list[list[float]] = [[] for _ in range(num_days)]
    init_rev_terms: list[float] = []
    init_gnd_terms: list[float] = []
    for idx in sunlit_indices:
        cand = step_candidates[idx][chosen_idx[idx]]
        init_rev_terms.append(cand[2])
        init_gnd_terms.append(cand[3])
        daily_dli_opt_buckets[day_indices[idx]].append(cand[4])

    daily_dli_opt = [math.fsum(b) for b in daily_dli_opt_buckets]
    daily_prod_opt = [_daily_crop_productivity(dli, crop) for dli in daily_dli_opt]
    prod_agri_sum = math.fsum(daily_prod_opt)
    pv_rev_acc = math.fsum(init_rev_terms)
    total_gnd_acc = math.fsum(init_gnd_terms)

    sweeps_run = 0
    for _sweep in range(max_coord_sweeps):
        sweeps_run += 1
        improved_any = False
        for idx in sunlit_indices:
            cands = step_candidates[idx]
            cur_c_idx = chosen_idx[idx]
            cur_cand = cands[cur_c_idx]
            d_idx = day_indices[idx]
            cur_day_dli = daily_dli_opt[d_idx]
            cur_day_prod = daily_prod_opt[d_idx]

            best_c_idx = cur_c_idx
            best_obj = _compute_dual_harvest_objective(
                pv_revenue_eur=pv_rev_acc,
                prod_agri_sum=prod_agri_sum,
                prod_ref_sum=prod_ref_sum,
                total_ground_irrad=total_gnd_acc,
                total_ref_ghi=total_ref_ghi,
                ref_crop_revenue_eur=ref_crop_revenue_eur,
                max_yield_ratio=max_yield_ratio,
                min_yield_ratio=min_yield_ratio,
                din_penalty_eur=din_penalty_eur,
                water_sensitivity=crop.water_saving_sensitivity,
                water_base_eur=water_base_eur,
            )
            best_day_dli = cur_day_dli
            best_day_prod = cur_day_prod
            best_rev = pv_rev_acc
            best_gnd = total_gnd_acc

            base_rev = pv_rev_acc - cur_cand[2]
            base_gnd = total_gnd_acc - cur_cand[3]
            base_dli = cur_day_dli - cur_cand[4]
            base_prod_sum = prod_agri_sum - cur_day_prod

            for c_idx, cand in enumerate(cands):
                if c_idx == cur_c_idx:
                    continue
                cand_rev = base_rev + cand[2]
                cand_gnd = max(0.0, base_gnd + cand[3])
                cand_day_dli = max(0.0, base_dli + cand[4])
                cand_day_prod = _daily_crop_productivity(cand_day_dli, crop)
                cand_prod_sum = base_prod_sum + cand_day_prod
                cand_obj = _compute_dual_harvest_objective(
                    pv_revenue_eur=cand_rev,
                    prod_agri_sum=cand_prod_sum,
                    prod_ref_sum=prod_ref_sum,
                    total_ground_irrad=cand_gnd,
                    total_ref_ghi=total_ref_ghi,
                    ref_crop_revenue_eur=ref_crop_revenue_eur,
                    max_yield_ratio=max_yield_ratio,
                    min_yield_ratio=min_yield_ratio,
                    din_penalty_eur=din_penalty_eur,
                    water_sensitivity=crop.water_saving_sensitivity,
                    water_base_eur=water_base_eur,
                )
                if cand_obj > best_obj + 1e-11:
                    best_obj = cand_obj
                    best_c_idx = c_idx
                    best_day_dli = cand_day_dli
                    best_day_prod = cand_day_prod
                    best_rev = cand_rev
                    best_gnd = cand_gnd

            if best_c_idx != cur_c_idx:
                chosen_idx[idx] = best_c_idx
                daily_dli_opt[d_idx] = best_day_dli
                daily_prod_opt[d_idx] = best_day_prod
                prod_agri_sum = base_prod_sum + best_day_prod
                pv_rev_acc = best_rev
                total_gnd_acc = best_gnd
                improved_any = True

        # Re-anchor accumulators with math.fsum at end of sweep to eliminate drift
        if improved_any:
            re_buckets: list[list[float]] = [[] for _ in range(num_days)]
            re_revs: list[float] = []
            re_gnds: list[float] = []
            for idx in sunlit_indices:
                c = step_candidates[idx][chosen_idx[idx]]
                re_revs.append(c[2])
                re_gnds.append(c[3])
                re_buckets[day_indices[idx]].append(c[4])
            daily_dli_opt = [math.fsum(b) for b in re_buckets]
            daily_prod_opt = [
                _daily_crop_productivity(dli, crop) for dli in daily_dli_opt
            ]
            prod_agri_sum = math.fsum(daily_prod_opt)
            pv_rev_acc = math.fsum(re_revs)
            total_gnd_acc = math.fsum(re_gnds)
        else:
            break

    # Assemble Strategy 3 trajectories & recompute exact summary via math.fsum
    opt_angles_deg: list[float] = [0.0] * num_steps
    opt_p_ac: list[float] = [0.0] * num_steps
    opt_ground: list[float] = [0.0] * num_steps
    opt_front: list[float] = [0.0] * num_steps
    opt_rear: list[float] = [0.0] * num_steps
    opt_row_shade: list[float] = [0.0] * num_steps

    for idx in sunlit_indices:
        c = step_candidates[idx][chosen_idx[idx]]
        opt_angles_deg[idx] = c[0]
        opt_p_ac[idx] = c[1]
        opt_ground[idx] = c[3]
        opt_front[idx] = c[5]
        opt_rear[idx] = c[6]
        opt_row_shade[idx] = c[7]

    opt_summary = _summarize_strategy(
        strategy_name="crop_aware_co_optimized",
        angles_deg=opt_angles_deg,
        bt_angles_deg=bt_angles_deg,
        p_ac_list=opt_p_ac,
        ground_irrad_list=opt_ground,
        front_poa_list=opt_front,
        rear_poa_list=opt_rear,
        row_shade_list=opt_row_shade,
        is_sunlit=is_sunlit,
        epex_prices=epex_prices,
        dt_hours=dt_hours,
        bifaciality=cfg.bifaciality,
        day_indices=day_indices,
        num_days=num_days,
        step_dli_factor=step_dli_factor,
        crop=crop,
        prod_ref_sum=prod_ref_sum,
        total_ref_ghi=total_ref_ghi,
        ref_crop_revenue_eur=ref_crop_revenue_eur,
        min_yield_ratio=min_yield_ratio,
        max_yield_ratio=max_yield_ratio,
        din_penalty_eur=din_penalty_eur,
        water_base_m3=water_base_m3,
        water_price=water_price,
        pv_ref_energy_kwh=pv_ref_energy_kwh,
        include_timeseries=include_timeseries,
    )

    # Negative-price feathering diagnostic deltas (co_optimized vs pv_only)
    neg_pv_rev_saved = float(opt_summary["pv_negative_price_revenue_eur"]) - float(
        pv_only_summary["pv_negative_price_revenue_eur"]
    )
    neg_extra_ground_par_kwh_m2 = math.fsum(
        (opt_ground[i] - pv_only_ground[i]) * dt_hours / 1000.0
        for i in sunlit_indices
        if epex_prices[i] < 0.0
    )

    fixed_val = float(fixed_summary["total_value_eur"])
    pv_only_val = float(pv_only_summary["total_value_eur"])
    opt_val = float(opt_summary["total_value_eur"])
    best_baseline_val = max(fixed_val, pv_only_val)

    return {
        "horizon": {
            "num_steps": num_steps,
            "num_days": num_days,
            "dt_hours": dt_hours,
            "horizon_hours": horizon_hours,
            "horizon_fraction": horizon_fraction,
            "negative_price_steps": neg_price_steps,
            "negative_price_hours": neg_price_steps * dt_hours,
        },
        "reference": {
            "pv_reference_gcr": ref_pv_gcr,
            "pv_reference_capacity_kw": ref_pv_cfg.dc_capacity_kw,
            "pv_reference_energy_kwh": pv_ref_energy_kwh,
            "open_field_mean_dli_mol_m2_day": mean_dli_ref,
            "open_field_crop_revenue_eur": ref_crop_revenue_eur,
        },
        "strategies": {
            "fixed_tilt_baseline": fixed_summary,
            "pv_only_tracking": pv_only_summary,
            "crop_aware_co_optimized": opt_summary,
        },
        "comparison": {
            "co_optimized_total_value_eur": opt_val,
            "best_baseline_total_value_eur": best_baseline_val,
            "total_value_gain_vs_fixed_eur": opt_val - fixed_val,
            "total_value_gain_vs_pv_only_eur": opt_val - pv_only_val,
            "pv_revenue_gain_vs_pv_only_eur": float(opt_summary["pv_revenue_eur"])
            - float(pv_only_summary["pv_revenue_eur"]),
            "crop_yield_gain_vs_pv_only_ratio": float(opt_summary["crop_yield_ratio"])
            - float(pv_only_summary["crop_yield_ratio"]),
            "dli_gain_vs_pv_only_mol_m2_day": float(opt_summary["mean_dli_mol_m2_day"])
            - float(pv_only_summary["mean_dli_mol_m2_day"]),
            "ler_gain_vs_pv_only": float(opt_summary["land_equivalent_ratio"])
            - float(pv_only_summary["land_equivalent_ratio"]),
            "ler_gain_vs_fixed": float(opt_summary["land_equivalent_ratio"])
            - float(fixed_summary["land_equivalent_ratio"]),
            "strict_dominance_over_baselines": opt_val >= best_baseline_val - 1e-9,
            "negative_price_pv_revenue_saved_eur": neg_pv_rev_saved,
            "negative_price_extra_ground_par_kwh_m2": neg_extra_ground_par_kwh_m2,
            "coord_ascent_sweeps_run": sweeps_run,
        },
    }
