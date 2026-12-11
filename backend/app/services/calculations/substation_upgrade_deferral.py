"""IEC 60076-7 Substation Transformer Thermal Load Sharing & NPV Upgrade Deferral Engine.

Pure standard-library calculation module providing:
1. IEC 60076-7 Clause 8.2 transformer thermal ODE integration (top-oil temperature
   and two-exponential winding hot-spot gradient) across ONAN, ONAF, OFAF, and ODAF
   cooling presets, with exact exponential stepping, multi-panel Gauss-Legendre
   insulation aging quadrature, and continuous-time intra-step peak hot-spot tracking.
2. IEC 60076-7 Clause 6 relative aging rate V(theta_h) for thermally-upgraded (110 C
   reference) and non-thermally-upgraded (98 C reference) paper insulation, cumulative
   Loss-of-Life (hours, days, years, life fraction), and Table 4 normal/emergency/
   bubble-risk compliance checks.
3. Multi-transformer impedance-based parallel load sharing (S_i proportional to
   S_rated_i / z_pu_i), optimal active thermal/loss reconfiguration dispatch, and
   automatic N-1 worst-unit contingency simulation with exact bisected thermal
   headroom and peak-shaving sizing.
4. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with
   width renormalization and primal-dual KKT reconstruction) for substation BESS
   peak-shaving and tariff arbitrage under bidirectional thermal ceilings and
   negative prices.
5. Multi-year compound annual load-growth (CAGR) projection, post-BESS IEC thermal
   verification, exact years of upgrade deferral, discounted NPV deferral valuation,
   and strict baseline/with-BESS/delta reporting.

All functions are side-effect free (no DB, I/O, network, env, or wall-clock access),
use ``math.fsum`` exclusively for floating-point summation, and never mutate caller
inputs.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Constants & IEC 60076-7 Tables
# ---------------------------------------------------------------------------

CoolingMode = Literal["ONAN", "ONAF", "OFAF", "ODAF"]
InsulationType = Literal["thermally_upgraded", "non_thermally_upgraded"]
SharingMode = Literal["impedance", "optimal_thermal", "optimal_loss"]
ComplianceMode = Literal["n_minus_1", "n_minus_0"]

_HOURS_PER_YEAR = 8760.0
_HOURS_PER_DAY = 24.0
_MINUTES_PER_HOUR = 60.0

# Default IEC 60076-7 Clause 6 design insulation life (hours, ~20.55 years)
_DEFAULT_INSULATION_LIFE_HOURS = 180_000.0

# IEC 60076-7 Table 4 temperature (deg C) and load-factor (p.u.) limits
# for medium/large power transformers
_DEFAULT_LIMITS: dict[str, float] = {
    "normal_cyclic_hot_spot_c": 120.0,
    "normal_cyclic_top_oil_c": 105.0,
    "normal_cyclic_load_factor": 1.5,
    "long_term_emergency_hot_spot_c": 140.0,
    "long_term_emergency_top_oil_c": 115.0,
    "long_term_emergency_load_factor": 1.8,
    "short_term_emergency_hot_spot_c": 160.0,
    "short_term_emergency_top_oil_c": 115.0,
    "short_term_emergency_load_factor": 2.0,
    "bubble_risk_warning_c": 140.0,
    "bubble_risk_critical_c": 160.0,
}

# 6-point Gauss-Legendre quadrature nodes and weights on [0, 1] (degree-11 exactness)
_GL6_NODES: tuple[float, ...] = (
    0.033765242898423975,
    0.16939530676686776,
    0.38069040695840156,
    0.6193095930415985,
    0.8306046932331322,
    0.966234757101576,
)
_GL6_WEIGHTS: tuple[float, ...] = (
    0.08566224618958519,
    0.18038078652406936,
    0.23395696728634552,
    0.23395696728634552,
    0.18038078652406936,
    0.08566224618958519,
)

# Max sub-panel duration (minutes) for 6-point Gauss-Legendre aging quadrature
# and intra-step peak hot-spot bracketing.
_MAX_QUADRATURE_PANEL_MIN = 7.5


@dataclass(frozen=True)
class IECThermalParameters:
    """IEC 60076-7 Table 5 thermal parameters for a cooling mode."""

    cooling_mode: CoolingMode
    x: float  # Oil exponent (-)
    y: float  # Winding exponent (-)
    k11: float  # Thermal model constant (-)
    k21: float  # Thermal model constant (-)
    k22: float  # Thermal model constant (-)
    tau_o_min: float  # Oil time constant (minutes)
    tau_w_min: float  # Winding time constant (minutes)
    loss_ratio_r: float  # Ratio of load losses at rated current to no-load losses (-)
    delta_theta_or_k: float  # Top-oil temperature rise at rated load (K)
    delta_theta_hr_k: float  # Hot-spot-to-top-oil gradient at rated load (K)


IEC_COOLING_PRESETS: dict[CoolingMode, IECThermalParameters] = {
    "ONAN": IECThermalParameters(
        cooling_mode="ONAN",
        x=0.8,
        y=1.3,
        k11=0.5,
        k21=2.0,
        k22=2.0,
        tau_o_min=210.0,
        tau_w_min=10.0,
        loss_ratio_r=6.0,
        delta_theta_or_k=52.0,
        delta_theta_hr_k=26.0,
    ),
    "ONAF": IECThermalParameters(
        cooling_mode="ONAF",
        x=0.8,
        y=1.3,
        k11=0.5,
        k21=2.0,
        k22=2.0,
        tau_o_min=150.0,
        tau_w_min=7.0,
        loss_ratio_r=6.0,
        delta_theta_or_k=52.0,
        delta_theta_hr_k=26.0,
    ),
    "OFAF": IECThermalParameters(
        cooling_mode="OFAF",
        x=1.0,
        y=1.3,
        k11=1.0,
        k21=1.3,
        k22=1.0,
        tau_o_min=90.0,
        tau_w_min=7.0,
        loss_ratio_r=6.0,
        delta_theta_or_k=56.0,
        delta_theta_hr_k=22.0,
    ),
    "ODAF": IECThermalParameters(
        cooling_mode="ODAF",
        x=1.0,
        y=2.0,
        k11=1.0,
        k21=1.0,
        k22=1.0,
        tau_o_min=90.0,
        tau_w_min=7.0,
        loss_ratio_r=6.0,
        delta_theta_or_k=49.0,
        delta_theta_hr_k=29.0,
    ),
}


@dataclass(frozen=True)
class _TransformerSpec:
    """Validated internal representation of a substation transformer."""

    transformer_id: str
    rated_mva: float
    impedance_pu: float
    thermal: IECThermalParameters
    insulation_type: InsulationType
    insulation_life_hours: float
    no_load_loss_kw: float
    load_loss_kw: float


@dataclass(frozen=True)
class _BessSpec:
    """Validated internal representation of a substation BESS."""

    energy_capacity_mwh: float
    max_charge_mw: float
    max_discharge_mw: float
    charge_efficiency: float
    discharge_efficiency: float
    soc_min_mwh: float
    soc_max_mwh: float
    soc_init_mwh: float
    soc_terminal_min_mwh: float
    soc_terminal_max_mwh: float
    charge_degradation_eur_per_mwh: float
    discharge_degradation_eur_per_mwh: float
    annual_degradation_rate: float


@dataclass(frozen=True)
class _ThermalRunSummary:
    """Compact internal summary of a thermal simulation (avoids allocating lists during bisection)."""

    peak_hot_spot_c: float
    peak_hot_spot_step_end_c: float
    peak_top_oil_c: float
    peak_load_factor: float
    final_top_oil_c: float
    final_hot_spot_c: float
    lol_hours: float
    hours_above_120_c: float
    hours_above_140_c: float
    hours_above_160_c: float


# ---------------------------------------------------------------------------
# Validation Helpers (Strict NaN / Inf / bool / Range Enforcement)
# ---------------------------------------------------------------------------


def _require_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    """Validate a finite numeric scalar (rejecting bool, NaN, and +/-Inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and out <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {out}")
        if not strict_min and out < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {out}")
    if max_value is not None:
        if strict_max and out >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {out}")
        if not strict_max and out > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {out}")
    return out


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate an integer scalar (rejecting bool and floats)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> tuple[float, ...]:
    """Validate a non-empty sequence of finite real numbers."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) does not match expected length ({expected_len})"
        )
    result: list[float] = []
    for idx, item in enumerate(value):
        result.append(
            _require_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
                strict_max=strict_max,
            )
        )
    return tuple(result)


def _broadcast_float_sequence(
    value: Any,
    name: str,
    length: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> tuple[float, ...]:
    """Accept either a scalar float or a length-matched sequence of floats."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _require_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        return (scalar,) * length
    return _require_float_sequence(
        value,
        name,
        expected_len=length,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
        strict_max=strict_max,
    )


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    """Validate that a payload or nested block is a Mapping."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _parse_cooling_mode(value: Any, name: str = "cooling_mode") -> CoolingMode:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be one of ONAN, ONAF, OFAF, ODAF")
    upper = value.upper()
    if upper == "ONAN":
        return "ONAN"
    if upper == "ONAF":
        return "ONAF"
    if upper == "OFAF":
        return "OFAF"
    if upper == "ODAF":
        return "ODAF"
    raise ValueError(f"{name} must be one of ONAN, ONAF, OFAF, ODAF, got {value!r}")


def _parse_insulation_type(value: Any, name: str = "insulation_type") -> InsulationType:
    if value == "thermally_upgraded":
        return "thermally_upgraded"
    if value == "non_thermally_upgraded":
        return "non_thermally_upgraded"
    raise ValueError(
        f"{name} must be 'thermally_upgraded' or 'non_thermally_upgraded', got {value!r}"
    )


def _parse_thermal_params(
    spec: Mapping[str, Any], prefix: str = ""
) -> IECThermalParameters:
    """Resolve IEC 60076-7 Table 5 preset with optional parameter overrides."""
    mode = _parse_cooling_mode(
        spec.get("cooling_mode", "ONAF"), f"{prefix}cooling_mode"
    )
    preset = IEC_COOLING_PRESETS[mode]
    return IECThermalParameters(
        cooling_mode=mode,
        x=_require_float(
            spec.get("x", preset.x), f"{prefix}x", min_value=0.0, strict_min=True
        ),
        y=_require_float(
            spec.get("y", preset.y), f"{prefix}y", min_value=0.0, strict_min=True
        ),
        k11=_require_float(
            spec.get("k11", preset.k11), f"{prefix}k11", min_value=0.0, strict_min=True
        ),
        k21=_require_float(spec.get("k21", preset.k21), f"{prefix}k21", min_value=1.0),
        k22=_require_float(
            spec.get("k22", preset.k22), f"{prefix}k22", min_value=0.0, strict_min=True
        ),
        tau_o_min=_require_float(
            spec.get("tau_o_min", preset.tau_o_min),
            f"{prefix}tau_o_min",
            min_value=0.0,
            strict_min=True,
        ),
        tau_w_min=_require_float(
            spec.get("tau_w_min", preset.tau_w_min),
            f"{prefix}tau_w_min",
            min_value=0.0,
            strict_min=True,
        ),
        loss_ratio_r=_require_float(
            spec.get("loss_ratio_r", preset.loss_ratio_r),
            f"{prefix}loss_ratio_r",
            min_value=0.0,
        ),
        delta_theta_or_k=_require_float(
            spec.get("delta_theta_or_k", preset.delta_theta_or_k),
            f"{prefix}delta_theta_or_k",
            min_value=0.0,
            strict_min=True,
        ),
        delta_theta_hr_k=_require_float(
            spec.get("delta_theta_hr_k", preset.delta_theta_hr_k),
            f"{prefix}delta_theta_hr_k",
            min_value=0.0,
            strict_min=True,
        ),
    )


def _parse_limits(limits_override: Any) -> dict[str, float]:
    """Parse optional IEC 60076-7 Table 4 limit overrides."""
    limits = dict(_DEFAULT_LIMITS)
    if limits_override is None:
        return limits
    mapping = _require_mapping(limits_override, "thermal_limits")
    for key, val in mapping.items():
        if key not in limits:
            raise ValueError(f"Unknown thermal limit key: {key!r}")
        limits[key] = _require_float(
            val, f"thermal_limits.{key}", min_value=0.0, strict_min=True
        )
    if limits["normal_cyclic_hot_spot_c"] > limits["long_term_emergency_hot_spot_c"]:
        raise ValueError(
            "normal_cyclic_hot_spot_c must be <= long_term_emergency_hot_spot_c"
        )
    if (
        limits["long_term_emergency_hot_spot_c"]
        > limits["short_term_emergency_hot_spot_c"]
    ):
        raise ValueError(
            "long_term_emergency_hot_spot_c must be <= short_term_emergency_hot_spot_c"
        )
    return limits


def _parse_transformers(raw_list: Any) -> tuple[_TransformerSpec, ...]:
    """Validate a non-empty sequence of transformer definitions."""
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ValueError(
            "transformers must be a non-empty sequence of transformer mappings"
        )
    if len(raw_list) == 0:
        raise ValueError("transformers must contain at least one transformer")
    specs: list[_TransformerSpec] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list):
        m = _require_mapping(item, f"transformers[{idx}]")
        raw_id = m.get("id", f"T{idx + 1}")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"transformers[{idx}].id must be a non-empty string")
        tx_id = raw_id.strip()
        if tx_id in seen_ids:
            raise ValueError(f"Duplicate transformer id: {tx_id!r}")
        seen_ids.add(tx_id)
        rated_mva = _require_float(
            m.get("rated_mva"),
            f"transformers[{idx}].rated_mva",
            min_value=0.0,
            strict_min=True,
        )
        impedance_pu = _require_float(
            m.get("impedance_pu", 0.10),
            f"transformers[{idx}].impedance_pu",
            min_value=0.0,
            strict_min=True,
        )
        thermal = _parse_thermal_params(m, prefix=f"transformers[{idx}].")
        insulation_type = _parse_insulation_type(
            m.get("insulation_type", "thermally_upgraded"),
            f"transformers[{idx}].insulation_type",
        )
        life_hours = _require_float(
            m.get("insulation_life_hours", _DEFAULT_INSULATION_LIFE_HOURS),
            f"transformers[{idx}].insulation_life_hours",
            min_value=0.0,
            strict_min=True,
        )
        # Default typical power transformer losses (~0.075% no-load, ~0.45% rated load loss)
        default_nll_kw = rated_mva * 0.75
        default_ll_kw = default_nll_kw * thermal.loss_ratio_r
        no_load_loss_kw = _require_float(
            m.get("no_load_loss_kw", default_nll_kw),
            f"transformers[{idx}].no_load_loss_kw",
            min_value=0.0,
        )
        load_loss_kw = _require_float(
            m.get("load_loss_kw", default_ll_kw),
            f"transformers[{idx}].load_loss_kw",
            min_value=0.0,
        )
        specs.append(
            _TransformerSpec(
                transformer_id=tx_id,
                rated_mva=rated_mva,
                impedance_pu=impedance_pu,
                thermal=thermal,
                insulation_type=insulation_type,
                insulation_life_hours=life_hours,
                no_load_loss_kw=no_load_loss_kw,
                load_loss_kw=load_loss_kw,
            )
        )
    return tuple(specs)


def _parse_bess_spec(raw: Mapping[str, Any]) -> _BessSpec:
    """Validate a substation BESS specification."""
    capacity = _require_float(
        raw.get("energy_capacity_mwh"), "bess.energy_capacity_mwh", min_value=0.0
    )
    if "max_power_mw" in raw:
        p_sym = _require_float(raw["max_power_mw"], "bess.max_power_mw", min_value=0.0)
        p_ch = _require_float(
            raw.get("max_charge_mw", p_sym), "bess.max_charge_mw", min_value=0.0
        )
        p_dis = _require_float(
            raw.get("max_discharge_mw", p_sym), "bess.max_discharge_mw", min_value=0.0
        )
    else:
        p_ch = _require_float(
            raw.get("max_charge_mw"), "bess.max_charge_mw", min_value=0.0
        )
        p_dis = _require_float(
            raw.get("max_discharge_mw"), "bess.max_discharge_mw", min_value=0.0
        )

    if "round_trip_efficiency" in raw and (
        "charge_efficiency" not in raw and "discharge_efficiency" not in raw
    ):
        rte = _require_float(
            raw["round_trip_efficiency"],
            "bess.round_trip_efficiency",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        eta_c = math.sqrt(rte)
        eta_d = math.sqrt(rte)
    else:
        eta_c = _require_float(
            raw.get("charge_efficiency", 0.95),
            "bess.charge_efficiency",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        eta_d = _require_float(
            raw.get("discharge_efficiency", 0.95),
            "bess.discharge_efficiency",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )

    if "soc_min_mwh" in raw:
        soc_min = _require_float(
            raw["soc_min_mwh"], "bess.soc_min_mwh", min_value=0.0, max_value=capacity
        )
    else:
        soc_min_frac = _require_float(
            raw.get("soc_min_fraction", 0.1),
            "bess.soc_min_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_min = capacity * soc_min_frac

    if "soc_max_mwh" in raw:
        soc_max = _require_float(
            raw["soc_max_mwh"],
            "bess.soc_max_mwh",
            min_value=soc_min,
            max_value=capacity,
        )
    else:
        soc_max_frac = _require_float(
            raw.get("soc_max_fraction", 0.9),
            "bess.soc_max_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_max = capacity * soc_max_frac
        if soc_max < soc_min:
            raise ValueError("bess.soc_max_fraction must be >= bess.soc_min_fraction")

    if "soc_init_mwh" in raw:
        soc_init = _require_float(
            raw["soc_init_mwh"],
            "bess.soc_init_mwh",
            min_value=soc_min,
            max_value=soc_max,
        )
    else:
        soc_init_frac = _require_float(
            raw.get("soc_init_fraction", 0.5),
            "bess.soc_init_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_init = min(soc_max, max(soc_min, capacity * soc_init_frac))

    cyclic = _require_bool(raw.get("cyclic_soc", False), "bess.cyclic_soc")
    default_term_min = soc_init if cyclic else soc_min
    default_term_max = soc_max
    soc_term_min = _require_float(
        raw.get("soc_terminal_min_mwh", default_term_min),
        "bess.soc_terminal_min_mwh",
        min_value=soc_min,
        max_value=soc_max,
    )
    soc_term_max = _require_float(
        raw.get("soc_terminal_max_mwh", default_term_max),
        "bess.soc_terminal_max_mwh",
        min_value=soc_term_min,
        max_value=soc_max,
    )

    deg_sym = _require_float(
        raw.get("degradation_cost_eur_per_mwh", 0.0),
        "bess.degradation_cost_eur_per_mwh",
        min_value=0.0,
    )
    deg_c = _require_float(
        raw.get("charge_degradation_eur_per_mwh", deg_sym * 0.5),
        "bess.charge_degradation_eur_per_mwh",
        min_value=0.0,
    )
    deg_d = _require_float(
        raw.get("discharge_degradation_eur_per_mwh", deg_sym * 0.5),
        "bess.discharge_degradation_eur_per_mwh",
        min_value=0.0,
    )
    annual_deg = _require_float(
        raw.get("annual_degradation_rate", 0.0),
        "bess.annual_degradation_rate",
        min_value=0.0,
        max_value=0.25,
    )

    return _BessSpec(
        energy_capacity_mwh=capacity,
        max_charge_mw=p_ch,
        max_discharge_mw=p_dis,
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
        soc_min_mwh=soc_min,
        soc_max_mwh=soc_max,
        soc_init_mwh=soc_init,
        soc_terminal_min_mwh=soc_term_min,
        soc_terminal_max_mwh=soc_term_max,
        charge_degradation_eur_per_mwh=deg_c,
        discharge_degradation_eur_per_mwh=deg_d,
        annual_degradation_rate=annual_deg,
    )


def _degrade_bess_for_year(spec: _BessSpec, year: int) -> _BessSpec:
    """Scale BESS energy capacity and SoC bounds by annual capacity fade."""
    if spec.annual_degradation_rate == 0.0 or year == 0:
        return spec
    factor = (1.0 - spec.annual_degradation_rate) ** year
    return _BessSpec(
        energy_capacity_mwh=spec.energy_capacity_mwh * factor,
        max_charge_mw=spec.max_charge_mw,
        max_discharge_mw=spec.max_discharge_mw,
        charge_efficiency=spec.charge_efficiency,
        discharge_efficiency=spec.discharge_efficiency,
        soc_min_mwh=spec.soc_min_mwh * factor,
        soc_max_mwh=spec.soc_max_mwh * factor,
        soc_init_mwh=spec.soc_init_mwh * factor,
        soc_terminal_min_mwh=spec.soc_terminal_min_mwh * factor,
        soc_terminal_max_mwh=spec.soc_terminal_max_mwh * factor,
        charge_degradation_eur_per_mwh=spec.charge_degradation_eur_per_mwh,
        discharge_degradation_eur_per_mwh=spec.discharge_degradation_eur_per_mwh,
        annual_degradation_rate=spec.annual_degradation_rate,
    )


# ---------------------------------------------------------------------------
# 1. IEC 60076-7 Clause 6 & 8.2 Thermal & Insulation Aging Physics
# ---------------------------------------------------------------------------


def compute_iec_aging_rate(
    hot_spot_c: float,
    insulation_type: InsulationType = "thermally_upgraded",
) -> float:
    """Compute IEC 60076-7 Clause 6 relative thermal aging rate V(theta_h).

    Args:
        hot_spot_c: Winding hot-spot temperature (deg C). Must be > -273.0.
        insulation_type: ``"thermally_upgraded"`` (110 deg C reference, Eq. 2)
            or ``"non_thermally_upgraded"`` (98 deg C reference, Eq. 1).

    Returns:
        Dimensionless relative aging rate V(theta_h) (1.0 at reference temperature).
    """
    theta_h = _require_float(
        hot_spot_c, "hot_spot_c", min_value=-273.0, strict_min=True
    )
    ins = _parse_insulation_type(insulation_type)
    return _aging_rate_fast(theta_h, ins == "thermally_upgraded")


_MAX_NON_TU_AGING_EXP2 = 500.0


def _aging_rate_fast(theta_h: float, is_thermally_upgraded: bool) -> float:
    """Fast validated-input aging rate evaluator for inner quadrature loops."""
    if is_thermally_upgraded:
        if theta_h <= -273.0:
            return 0.0
        exponent = (15000.0 / 383.0) - (15000.0 / (theta_h + 273.0))
        if exponent < -745.0:
            return 0.0
        return math.exp(min(exponent, 709.0))
    exp2 = (theta_h - 98.0) / 6.0
    if exp2 < -1074.0:
        return 0.0
    if exp2 > _MAX_NON_TU_AGING_EXP2:
        return math.pow(2.0, _MAX_NON_TU_AGING_EXP2)
    return math.pow(2.0, exp2)


def _steady_state_iec(
    k_pu: float,
    theta_a: float,
    params: IECThermalParameters,
) -> tuple[float, float, float]:
    """Compute exact IEC 60076-7 steady-state (theta_o, delta_h1, delta_h2)."""
    r_loss = params.loss_ratio_r
    oil_ratio = (1.0 + k_pu * k_pu * r_loss) / (1.0 + r_loss)
    theta_o_u = theta_a + (oil_ratio**params.x) * params.delta_theta_or_k
    k_pow_y = (k_pu**params.y) if k_pu > 0.0 else 0.0
    delta_h1_u = params.k21 * k_pow_y * params.delta_theta_hr_k
    delta_h2_u = (params.k21 - 1.0) * k_pow_y * params.delta_theta_hr_k
    return theta_o_u, delta_h1_u, delta_h2_u


def _gl6_subinterval_aging(
    const_u: float,
    d_o: float,
    d_1: float,
    d_2: float,
    inv_o: float,
    inv_1: float,
    inv_2: float,
    s_lo: float,
    s_hi: float,
    is_tu: bool,
) -> tuple[float, float]:
    """Evaluate 6-point Gauss-Legendre aging integral (hours) and hot-spot span on [s_lo, s_hi] (min)."""
    width_min = s_hi - s_lo
    width_hours = width_min / _MINUTES_PER_HOUR
    hs_start = (
        const_u
        + d_o * math.exp(-s_lo * inv_o)
        + d_1 * math.exp(-s_lo * inv_1)
        - d_2 * math.exp(-s_lo * inv_2)
    )
    hs_end = (
        const_u
        + d_o * math.exp(-s_hi * inv_o)
        + d_1 * math.exp(-s_hi * inv_1)
        - d_2 * math.exp(-s_hi * inv_2)
    )
    hs_min = hs_start if hs_start <= hs_end else hs_end
    hs_max = hs_start if hs_start >= hs_end else hs_end

    terms: list[float] = []
    for node, weight in zip(_GL6_NODES, _GL6_WEIGHTS, strict=True):
        s = s_lo + node * width_min
        hs = (
            const_u
            + d_o * math.exp(-s * inv_o)
            + d_1 * math.exp(-s * inv_1)
            - d_2 * math.exp(-s * inv_2)
        )
        if hs < hs_min:
            hs_min = hs
        if hs > hs_max:
            hs_max = hs
        terms.append(weight * _aging_rate_fast(hs, is_tu))
    return width_hours * math.fsum(terms), hs_max - hs_min


def _integrate_panel_aging_adaptive(
    const_u: float,
    d_o: float,
    d_1: float,
    d_2: float,
    inv_o: float,
    inv_1: float,
    inv_2: float,
    tau_1: float,
    s_lo: float,
    s_hi: float,
    is_tu: bool,
    coarse_val: float,
    depth: int,
) -> float:
    """Adaptively bisect GL6 aging quadrature until span <= 4 C and rel err <= 1e-12."""
    s_mid = 0.5 * (s_lo + s_hi)
    i_left, span_left = _gl6_subinterval_aging(
        const_u, d_o, d_1, d_2, inv_o, inv_1, inv_2, s_lo, s_mid, is_tu
    )
    i_right, span_right = _gl6_subinterval_aging(
        const_u, d_o, d_1, d_2, inv_o, inv_1, inv_2, s_mid, s_hi, is_tu
    )
    i_fine = i_left + i_right
    half_dt = s_mid - s_lo
    max_span = span_left if span_left >= span_right else span_right
    if depth >= 8 or (
        abs(i_fine - coarse_val) <= 1e-12 * max(1e-15, abs(i_fine))
        and max_span <= 4.0
        and half_dt <= 0.5 * tau_1
    ):
        return i_fine

    left_val = (
        i_left
        if (
            span_left <= 4.0
            and half_dt <= 0.5 * tau_1
            and abs(i_fine - coarse_val) <= 1e-11 * max(1e-15, abs(i_fine))
        )
        else _integrate_panel_aging_adaptive(
            const_u,
            d_o,
            d_1,
            d_2,
            inv_o,
            inv_1,
            inv_2,
            tau_1,
            s_lo,
            s_mid,
            is_tu,
            i_left,
            depth + 1,
        )
    )
    right_val = (
        i_right
        if (
            span_right <= 4.0
            and half_dt <= 0.5 * tau_1
            and abs(i_fine - coarse_val) <= 1e-11 * max(1e-15, abs(i_fine))
        )
        else _integrate_panel_aging_adaptive(
            const_u,
            d_o,
            d_1,
            d_2,
            inv_o,
            inv_1,
            inv_2,
            tau_1,
            s_mid,
            s_hi,
            is_tu,
            i_right,
            depth + 1,
        )
    )
    return left_val + right_val


def _find_panel_peak_hot_spot(
    theta_o_0: float,
    d_o: float,
    tau_o_eff: float,
    h1_0: float,
    d_1: float,
    tau_1: float,
    h2_0: float,
    d_2: float,
    tau_2: float,
    theta_o_u: float,
    h1_u: float,
    h2_u: float,
    dt_panel: float,
    gl_evals: tuple[float, float, float, float, float, float],
    hs_start: float,
    hs_end: float,
) -> float:
    """Find exact maximum of theta_h(s) on [0, dt_panel] via closed-form / root bracketing.

    theta_h(s) = (theta_o_u + h1_u - h2_u)
                 + d_o * exp(-s / tau_o_eff)
                 + d_1 * exp(-s / tau_1)
                 - d_2 * exp(-s / tau_2)
    where d_o = theta_o_0 - theta_o_u, d_1 = h1_0 - h1_u, d_2 = h2_0 - h2_u.
    """
    _ = (theta_o_0, h1_0, h2_0)
    best = hs_start if hs_start >= hs_end else hs_end
    for val in gl_evals:
        if val > best:
            best = val

    # Derivative d(theta_h)/ds = -(d_o/tau_o_eff)*e^{-s/tau_o_eff}
    #                            -(d_1/tau_1)*e^{-s/tau_1}
    #                            +(d_2/tau_2)*e^{-s/tau_2}
    c_o = -d_o / tau_o_eff
    c_1 = -d_1 / tau_1
    c_2 = d_2 / tau_2
    inv_o = 1.0 / tau_o_eff
    inv_1 = 1.0 / tau_1
    inv_2 = 1.0 / tau_2
    const_term = theta_o_u + h1_u - h2_u

    # Combine any coincident decay rates and drop zero-coefficient terms.
    raw_terms = sorted(((inv_o, c_o), (inv_1, c_1), (inv_2, c_2)), key=lambda x: x[0])
    rate_tol = 1e-15 * max(1.0, raw_terms[-1][0])
    merged: list[tuple[float, float]] = []
    for rate, coeff in raw_terms:
        if merged and abs(rate - merged[-1][0]) <= rate_tol:
            merged[-1] = (merged[-1][0], merged[-1][1] + coeff)
        else:
            merged.append((rate, coeff))
    active = [(rate, coeff) for rate, coeff in merged if coeff != 0.0]

    if len(active) <= 1:
        return best

    if len(active) == 2:
        (r0, a0), (r1, a1) = active
        if a0 * a1 < 0.0:
            ratio = -a1 / a0
            if ratio > 0.0 and math.isfinite(ratio):
                t_star = math.log(ratio) / (r1 - r0)
                if 0.0 < t_star < dt_panel:
                    hs_star = (
                        const_term
                        + d_o * math.exp(-t_star * inv_o)
                        + d_1 * math.exp(-t_star * inv_1)
                        - d_2 * math.exp(-t_star * inv_2)
                    )
                    if hs_star > best:
                        best = hs_star
        return best

    # Exact 3-exponential monotonicity partition:
    # Factor out exp(-r_a * t) > 0 where r_a = min(inv_o, inv_1, inv_2), leaving
    #   g(t) = a_a + a_b * exp(-alpha_b * t) + a_c * exp(-alpha_c * t)
    # with 0 < alpha_b < alpha_c. g'(t) = 0 has at most one closed-form root t_crit,
    # so g(t) is strictly monotonic on each subinterval of [0, t_crit, dt_panel].
    (r_a, a_a), (r_b, a_b), (r_c, a_c) = active
    alpha_b = r_b - r_a
    alpha_c = r_c - r_a

    grid_ts: list[float] = [0.0]
    if a_b * a_c < 0.0:
        ratio = -(a_c * alpha_c) / (a_b * alpha_b)
        if ratio > 0.0 and math.isfinite(ratio):
            t_crit = math.log(ratio) / (alpha_c - alpha_b)
            if 0.0 < t_crit < dt_panel:
                grid_ts.append(t_crit)
                hs_crit = (
                    const_term
                    + d_o * math.exp(-t_crit * inv_o)
                    + d_1 * math.exp(-t_crit * inv_1)
                    - d_2 * math.exp(-t_crit * inv_2)
                )
                if hs_crit > best:
                    best = hs_crit
    grid_ts.append(dt_panel)

    prev_t = grid_ts[0]
    prev_g = a_a + a_b + a_c
    for cur_t in grid_ts[1:]:
        cur_g = (
            a_a + a_b * math.exp(-alpha_b * cur_t) + a_c * math.exp(-alpha_c * cur_t)
        )
        # Local maximum of theta_h occurs iff derivative g transitions + -> -
        if prev_g > 0.0 and cur_g < 0.0:
            lo = prev_t
            hi = cur_t
            for _ in range(60):
                mid = 0.5 * (lo + hi)
                if mid == lo or mid == hi:
                    break
                mid_g = (
                    a_a
                    + a_b * math.exp(-alpha_b * mid)
                    + a_c * math.exp(-alpha_c * mid)
                )
                if mid_g > 0.0:
                    lo = mid
                else:
                    hi = mid
            t_star = 0.5 * (lo + hi)
            hs_star = (
                const_term
                + d_o * math.exp(-t_star * inv_o)
                + d_1 * math.exp(-t_star * inv_1)
                - d_2 * math.exp(-t_star * inv_2)
            )
            if hs_star > best:
                best = hs_star
        prev_t = cur_t
        prev_g = cur_g
    return best


def _run_iec_thermal_core(
    load_factors: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    params: IECThermalParameters,
    insulation_type: InsulationType,
    *,
    init_top_oil_c: float,
    init_delta_h1_k: float,
    init_delta_h2_k: float,
    record_series: bool,
    compute_aging: bool = True,
) -> tuple[
    _ThermalRunSummary,
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
    list[float],
]:
    """Exact exponential IEC 60076-7 Clause 8.2 solver with adaptive GL6 aging quadrature."""
    dt_min = dt_hours * _MINUTES_PER_HOUR
    tau_o_eff = params.k11 * params.tau_o_min
    tau_1 = params.k22 * params.tau_w_min
    tau_2 = params.tau_o_min / params.k22
    inv_o = 1.0 / tau_o_eff
    inv_1 = 1.0 / tau_1
    inv_2 = 1.0 / tau_2

    # When only thermal peak compliance is needed (e.g., during bisection), exact
    # analytical exponential stepping needs just 1 panel per MTU with exact root-finding.
    # When aging is computed, scale base panel width with tau_1 and adaptively bisect
    # steep panels.
    if compute_aging:
        max_panel_min = min(_MAX_QUADRATURE_PANEL_MIN, max(0.5, 0.5 * tau_1))
        n_panels = max(1, math.ceil(dt_min / max_panel_min))
    else:
        n_panels = 1
    dt_panel = dt_min / n_panels
    dt_panel_hours = dt_hours / n_panels

    # Exact exponential decay factors for one sub-panel
    a_o_panel = -math.expm1(-dt_panel * inv_o)
    a_1_panel = -math.expm1(-dt_panel * inv_1)
    a_2_panel = -math.expm1(-dt_panel * inv_2)

    # Precomputed exponential decay factors at the 6 Gauss-Legendre nodes
    gl_eo = tuple(math.exp(-(node * dt_panel) * inv_o) for node in _GL6_NODES)
    gl_e1 = tuple(math.exp(-(node * dt_panel) * inv_1) for node in _GL6_NODES)
    gl_e2 = tuple(math.exp(-(node * dt_panel) * inv_2) for node in _GL6_NODES)

    is_tu = insulation_type == "thermally_upgraded"
    r_loss = params.loss_ratio_r
    inv_one_plus_r = 1.0 / (1.0 + r_loss)
    x_exp = params.x
    y_exp = params.y
    d_or = params.delta_theta_or_k
    d_hr = params.delta_theta_hr_k
    k21 = params.k21
    k21_m1 = k21 - 1.0

    theta_o = init_top_oil_c
    h1 = init_delta_h1_k
    h2 = init_delta_h2_k

    init_hs = theta_o + h1 - h2
    peak_hot_spot = init_hs
    peak_hot_spot_end = init_hs
    peak_top_oil = theta_o
    peak_k = 0.0

    top_oil_out: list[float] = []
    hot_spot_out: list[float] = []
    hot_spot_peak_out: list[float] = []
    delta_h1_out: list[float] = []
    delta_h2_out: list[float] = []
    step_lol_out: list[float] = []

    lol_terms: list[float] = []
    hours_120_terms: list[float] = []
    hours_140_terms: list[float] = []
    hours_160_terms: list[float] = []

    gl_w0, gl_w1, gl_w2, gl_w3, gl_w4, gl_w5 = _GL6_WEIGHTS
    eo0, eo1, eo2, eo3, eo4, eo5 = gl_eo
    e10, e11, e12, e13, e14, e15 = gl_e1
    e20, e21, e22, e23, e24, e25 = gl_e2

    for k_pu, theta_a in zip(load_factors, ambient_temps, strict=True):
        if k_pu > peak_k:
            peak_k = k_pu
        oil_ratio = (1.0 + k_pu * k_pu * r_loss) * inv_one_plus_r
        theta_o_u = theta_a + (oil_ratio**x_exp) * d_or
        k_pow_y = (k_pu**y_exp) if k_pu > 0.0 else 0.0
        h1_u = k21 * k_pow_y * d_hr
        h2_u = k21_m1 * k_pow_y * d_hr
        const_u = theta_o_u + h1_u - h2_u

        step_peak_hs = theta_o + h1 - h2
        step_lol_panels: list[float] = []

        for _ in range(n_panels):
            hs_start = theta_o + h1 - h2
            d_o = theta_o - theta_o_u
            d_1 = h1 - h1_u
            d_2 = h2 - h2_u

            if compute_aging:
                # Evaluate hot-spot at the 6 Gauss-Legendre nodes
                hs0 = const_u + d_o * eo0 + d_1 * e10 - d_2 * e20
                hs1 = const_u + d_o * eo1 + d_1 * e11 - d_2 * e21
                hs2 = const_u + d_o * eo2 + d_1 * e12 - d_2 * e22
                hs3 = const_u + d_o * eo3 + d_1 * e13 - d_2 * e23
                hs4 = const_u + d_o * eo4 + d_1 * e14 - d_2 * e24
                hs5 = const_u + d_o * eo5 + d_1 * e15 - d_2 * e25

                panel_lol = dt_panel_hours * math.fsum(
                    (
                        gl_w0 * _aging_rate_fast(hs0, is_tu),
                        gl_w1 * _aging_rate_fast(hs1, is_tu),
                        gl_w2 * _aging_rate_fast(hs2, is_tu),
                        gl_w3 * _aging_rate_fast(hs3, is_tu),
                        gl_w4 * _aging_rate_fast(hs4, is_tu),
                        gl_w5 * _aging_rate_fast(hs5, is_tu),
                    )
                )
            else:
                hs0 = hs1 = hs2 = hs3 = hs4 = hs5 = hs_start
                panel_lol = 0.0

            # Advance exact state to end of panel
            theta_o = theta_o + (theta_o_u - theta_o) * a_o_panel
            h1 = h1 + (h1_u - h1) * a_1_panel
            h2 = h2 + (h2_u - h2) * a_2_panel
            hs_end = theta_o + h1 - h2

            if theta_o > peak_top_oil:
                peak_top_oil = theta_o

            # Track min/max hot-spot across panel for adaptive quadrature & peak check
            panel_peak = hs_start if hs_start >= hs_end else hs_end
            panel_min = hs_start if hs_start <= hs_end else hs_end
            if compute_aging:
                for hs_val in (hs0, hs1, hs2, hs3, hs4, hs5):
                    if hs_val > panel_peak:
                        panel_peak = hs_val
                    if hs_val < panel_min:
                        panel_min = hs_val

                # Adaptively bisect panel aging integral whenever hot-spot swings steeply
                # or panel width exceeds tau_1 / 2 (handles fast-winding custom tau_w_min).
                if (panel_peak - panel_min) > 4.0 or dt_panel > 0.5 * tau_1:
                    panel_lol = _integrate_panel_aging_adaptive(
                        const_u=const_u,
                        d_o=d_o,
                        d_1=d_1,
                        d_2=d_2,
                        inv_o=inv_o,
                        inv_1=inv_1,
                        inv_2=inv_2,
                        tau_1=tau_1,
                        s_lo=0.0,
                        s_hi=dt_panel,
                        is_tu=is_tu,
                        coarse_val=panel_lol,
                        depth=0,
                    )
                step_lol_panels.append(panel_lol)

            # Invoke exact peak root-finding whenever mixed-sign exponential derivatives
            # can create an interior maximum (covers both k21 > 1 overshoot and ODAF
            # where cooling oil d_o > 0 competes with heating winding d_1 < 0).
            c_o = -d_o * inv_o
            c_1 = -d_1 * inv_1
            c_2 = d_2 * inv_2
            has_pos_d = c_o > 0.0 or c_1 > 0.0 or c_2 > 0.0
            has_neg_d = c_o < 0.0 or c_1 < 0.0 or c_2 < 0.0
            if panel_peak > max(hs_start, hs_end) or (has_pos_d and has_neg_d):
                panel_peak = _find_panel_peak_hot_spot(
                    theta_o_0=theta_o_u + d_o,
                    d_o=d_o,
                    tau_o_eff=tau_o_eff,
                    h1_0=h1_u + d_1,
                    d_1=d_1,
                    tau_1=tau_1,
                    h2_0=h2_u + d_2,
                    d_2=d_2,
                    tau_2=tau_2,
                    theta_o_u=theta_o_u,
                    h1_u=h1_u,
                    h2_u=h2_u,
                    dt_panel=dt_panel,
                    gl_evals=(hs0, hs1, hs2, hs3, hs4, hs5),
                    hs_start=hs_start,
                    hs_end=hs_end,
                )

            if panel_peak > step_peak_hs:
                step_peak_hs = panel_peak

            if compute_aging:
                # Weighted exceedance hours over quadrature nodes
                weighted_hs = (
                    (gl_w0, hs0),
                    (gl_w1, hs1),
                    (gl_w2, hs2),
                    (gl_w3, hs3),
                    (gl_w4, hs4),
                    (gl_w5, hs5),
                )
                w_120 = math.fsum(w for w, h in weighted_hs if h > 120.0)
                if w_120 > 0.0:
                    hours_120_terms.append(dt_panel_hours * w_120)
                w_140 = math.fsum(w for w, h in weighted_hs if h > 140.0)
                if w_140 > 0.0:
                    hours_140_terms.append(dt_panel_hours * w_140)
                w_160 = math.fsum(w for w, h in weighted_hs if h > 160.0)
                if w_160 > 0.0:
                    hours_160_terms.append(dt_panel_hours * w_160)

        step_lol = math.fsum(step_lol_panels)
        lol_terms.append(step_lol)

        hs_step_end = theta_o + h1 - h2
        if hs_step_end > peak_hot_spot_end:
            peak_hot_spot_end = hs_step_end
        if step_peak_hs > peak_hot_spot:
            peak_hot_spot = step_peak_hs

        if record_series:
            top_oil_out.append(theta_o)
            hot_spot_out.append(hs_step_end)
            hot_spot_peak_out.append(step_peak_hs)
            delta_h1_out.append(h1)
            delta_h2_out.append(h2)
            step_lol_out.append(step_lol)

    summary = _ThermalRunSummary(
        peak_hot_spot_c=peak_hot_spot,
        peak_hot_spot_step_end_c=peak_hot_spot_end,
        peak_top_oil_c=peak_top_oil,
        peak_load_factor=peak_k,
        final_top_oil_c=theta_o,
        final_hot_spot_c=theta_o + h1 - h2,
        lol_hours=math.fsum(lol_terms),
        hours_above_120_c=math.fsum(hours_120_terms),
        hours_above_140_c=math.fsum(hours_140_terms),
        hours_above_160_c=math.fsum(hours_160_terms),
    )
    return (
        summary,
        top_oil_out,
        hot_spot_out,
        hot_spot_peak_out,
        delta_h1_out,
        delta_h2_out,
        step_lol_out,
    )


def _build_compliance_dict(
    summary: _ThermalRunSummary,
    limits: Mapping[str, float],
) -> dict[str, Any]:
    """Evaluate IEC 60076-7 Table 4 compliance flags and margins."""
    normal_ok = (
        summary.peak_hot_spot_c <= limits["normal_cyclic_hot_spot_c"]
        and summary.peak_top_oil_c <= limits["normal_cyclic_top_oil_c"]
        and summary.peak_load_factor <= limits["normal_cyclic_load_factor"]
    )
    lte_ok = (
        summary.peak_hot_spot_c <= limits["long_term_emergency_hot_spot_c"]
        and summary.peak_top_oil_c <= limits["long_term_emergency_top_oil_c"]
        and summary.peak_load_factor <= limits["long_term_emergency_load_factor"]
    )
    ste_ok = (
        summary.peak_hot_spot_c <= limits["short_term_emergency_hot_spot_c"]
        and summary.peak_top_oil_c <= limits["short_term_emergency_top_oil_c"]
        and summary.peak_load_factor <= limits["short_term_emergency_load_factor"]
    )
    return {
        "normal_cyclic_compliant": normal_ok,
        "long_term_emergency_compliant": lte_ok,
        "short_term_emergency_compliant": ste_ok,
        "bubble_formation_warning": summary.peak_hot_spot_c
        > limits["bubble_risk_warning_c"],
        "bubble_formation_critical": summary.peak_hot_spot_c
        > limits["bubble_risk_critical_c"],
        "normal_hot_spot_margin_c": limits["normal_cyclic_hot_spot_c"]
        - summary.peak_hot_spot_c,
        "long_term_emergency_hot_spot_margin_c": (
            limits["long_term_emergency_hot_spot_c"] - summary.peak_hot_spot_c
        ),
        "short_term_emergency_hot_spot_margin_c": (
            limits["short_term_emergency_hot_spot_c"] - summary.peak_hot_spot_c
        ),
        "hours_above_120_c": summary.hours_above_120_c,
        "hours_above_140_c": summary.hours_above_140_c,
        "hours_above_160_c": summary.hours_above_160_c,
    }


def _resolve_initial_thermal_state(
    spec_or_payload: Mapping[str, Any],
    k0: float,
    theta_a0: float,
    params: IECThermalParameters,
) -> tuple[float, float, float]:
    """Resolve initial (theta_o, delta_h1, delta_h2) state."""
    ss_o, ss_h1, ss_h2 = _steady_state_iec(k0, theta_a0, params)
    has_explicit = any(
        key in spec_or_payload
        for key in ("initial_top_oil_c", "initial_delta_h1_k", "initial_delta_h2_k")
    )
    steady_state_init = _require_bool(
        spec_or_payload.get("steady_state_init", not has_explicit),
        "steady_state_init",
    )
    if steady_state_init and not has_explicit:
        return ss_o, ss_h1, ss_h2

    init_o = _require_float(
        spec_or_payload.get(
            "initial_top_oil_c", ss_o if steady_state_init else theta_a0
        ),
        "initial_top_oil_c",
        min_value=-100.0,
        max_value=300.0,
    )
    init_h1 = _require_float(
        spec_or_payload.get("initial_delta_h1_k", ss_h1 if steady_state_init else 0.0),
        "initial_delta_h1_k",
        min_value=0.0,
        max_value=300.0,
    )
    init_h2 = _require_float(
        spec_or_payload.get("initial_delta_h2_k", ss_h2 if steady_state_init else 0.0),
        "initial_delta_h2_k",
        min_value=0.0,
        max_value=300.0,
    )
    if init_o + init_h1 - init_h2 <= -273.0:
        raise ValueError(
            "Initial hot-spot temperature (initial_top_oil_c + initial_delta_h1_k "
            "- initial_delta_h2_k) must be > -273.0 deg C"
        )
    return init_o, init_h1, init_h2


def simulate_iec_60076_7_thermal(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate IEC 60076-7 Clause 8.2 thermal trajectory and insulation Loss-of-Life.

    Args:
        payload: Mapping containing:
            - ``load_factor`` (sequence of K >= 0, p.u.) OR ``load_mva`` + ``rated_mva`` (MVA)
            - ``ambient_temp_c`` (scalar or sequence, deg C, in (-100, 150))
            - ``dt_hours`` (float > 0, hours per step; default 1.0)
            - ``cooling_mode`` (``"ONAN"`` | ``"ONAF"`` | ``"OFAF"`` | ``"ODAF"``; default ``"ONAF"``)
            - optional IEC Table 5 overrides (``x``, ``y``, ``k11``, ``k21``, ``k22``,
              ``tau_o_min``, ``tau_w_min``, ``loss_ratio_r``, ``delta_theta_or_k``,
              ``delta_theta_hr_k``)
            - ``insulation_type`` (``"thermally_upgraded"`` | ``"non_thermally_upgraded"``)
            - ``insulation_life_hours`` (float > 0; default 180000.0)
            - optional initial state (``initial_top_oil_c``, ``initial_delta_h1_k``,
              ``initial_delta_h2_k``, ``steady_state_init``)
            - ``include_timeseries`` (bool; default True)

    Returns:
        Dictionary containing thermal parameters, peak temperatures, Loss-of-Life
        metrics, IEC Table 4 compliance report, and (optionally) full time-series.
    """
    data = _require_mapping(payload, "payload")
    if "load_factor" in data:
        load_factors = _require_float_sequence(
            data["load_factor"], "load_factor", min_value=0.0
        )
    elif "load_mva" in data and "rated_mva" in data:
        rated_mva = _require_float(
            data["rated_mva"], "rated_mva", min_value=0.0, strict_min=True
        )
        load_mva = _require_float_sequence(data["load_mva"], "load_mva", min_value=0.0)
        load_factors = tuple(s / rated_mva for s in load_mva)
    else:
        raise ValueError(
            "Provide either 'load_factor' or both 'load_mva' and 'rated_mva'"
        )

    n_steps = len(load_factors)
    ambient_temps = _broadcast_float_sequence(
        data.get("ambient_temp_c", 20.0),
        "ambient_temp_c",
        n_steps,
        min_value=-100.0,
        max_value=150.0,
        strict_min=True,
        strict_max=True,
    )
    dt_hours = _require_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    params = _parse_thermal_params(data)
    insulation_type = _parse_insulation_type(
        data.get("insulation_type", "thermally_upgraded")
    )
    life_hours = _require_float(
        data.get("insulation_life_hours", _DEFAULT_INSULATION_LIFE_HOURS),
        "insulation_life_hours",
        min_value=0.0,
        strict_min=True,
    )
    limits = _parse_limits(data.get("thermal_limits"))
    include_timeseries = _require_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )

    init_o, init_h1, init_h2 = _resolve_initial_thermal_state(
        data, load_factors[0], ambient_temps[0], params
    )
    (
        summary,
        top_oil_series,
        hot_spot_series,
        hot_spot_peak_series,
        delta_h1_series,
        delta_h2_series,
        step_lol_series,
    ) = _run_iec_thermal_core(
        load_factors=load_factors,
        ambient_temps=ambient_temps,
        dt_hours=dt_hours,
        params=params,
        insulation_type=insulation_type,
        init_top_oil_c=init_o,
        init_delta_h1_k=init_h1,
        init_delta_h2_k=init_h2,
        record_series=include_timeseries,
    )

    total_hours = n_steps * dt_hours
    avg_aging_rate = summary.lol_hours / total_hours
    annualized_lol_hours = summary.lol_hours * (_HOURS_PER_YEAR / total_hours)
    expected_life_years: float | None = (
        (life_hours / annualized_lol_hours) if annualized_lol_hours > 0.0 else None
    )

    out: dict[str, Any] = {
        "cooling_mode": params.cooling_mode,
        "insulation_type": insulation_type,
        "steps": n_steps,
        "dt_hours": dt_hours,
        "total_hours": total_hours,
        "parameters": {
            "x": params.x,
            "y": params.y,
            "k11": params.k11,
            "k21": params.k21,
            "k22": params.k22,
            "tau_o_min": params.tau_o_min,
            "tau_w_min": params.tau_w_min,
            "loss_ratio_r": params.loss_ratio_r,
            "delta_theta_or_k": params.delta_theta_or_k,
            "delta_theta_hr_k": params.delta_theta_hr_k,
        },
        "initial_state": {
            "top_oil_c": init_o,
            "delta_h1_k": init_h1,
            "delta_h2_k": init_h2,
            "hot_spot_c": init_o + init_h1 - init_h2,
        },
        "summary": {
            "peak_hot_spot_c": summary.peak_hot_spot_c,
            "peak_hot_spot_step_end_c": summary.peak_hot_spot_step_end_c,
            "peak_top_oil_c": summary.peak_top_oil_c,
            "peak_load_factor": summary.peak_load_factor,
            "final_top_oil_c": summary.final_top_oil_c,
            "final_hot_spot_c": summary.final_hot_spot_c,
            "loss_of_life_hours": summary.lol_hours,
            "loss_of_life_days": summary.lol_hours / _HOURS_PER_DAY,
            "loss_of_life_years": summary.lol_hours / _HOURS_PER_YEAR,
            "annualized_loss_of_life_hours": annualized_lol_hours,
            "annualized_loss_of_life_years": annualized_lol_hours / _HOURS_PER_YEAR,
            "life_consumed_fraction": summary.lol_hours / life_hours,
            "average_relative_aging_rate": avg_aging_rate,
            "expected_insulation_life_years": expected_life_years,
        },
        "compliance": _build_compliance_dict(summary, limits),
    }
    if include_timeseries:
        out["timeseries"] = {
            "top_oil_c": top_oil_series,
            "hot_spot_c": hot_spot_series,
            "hot_spot_peak_c": hot_spot_peak_series,
            "delta_h1_k": delta_h1_series,
            "delta_h2_k": delta_h2_series,
            "loss_of_life_hours": step_lol_series,
        }
    return out


# ---------------------------------------------------------------------------
# 2. Multi-Transformer Impedance Load Sharing & N-1 Contingency Analysis
# ---------------------------------------------------------------------------


def _impedance_weights(units: Sequence[_TransformerSpec]) -> tuple[float, ...]:
    """Exact passive parallel impedance sharing weights w_i = (S_i / z_i) / sum(S_j / z_j)."""
    admittances = tuple(u.rated_mva / u.impedance_pu for u in units)
    total_y = math.fsum(admittances)
    return tuple(y / total_y for y in admittances)


def _thermal_equalized_weights(units: Sequence[_TransformerSpec]) -> tuple[float, ...]:
    """Optimal active thermal equalization weights w_i = S_i / sum(S_j)."""
    total_s = math.fsum(u.rated_mva for u in units)
    return tuple(u.rated_mva / total_s for u in units)


def _minimum_loss_weights(units: Sequence[_TransformerSpec]) -> tuple[float, ...]:
    """Optimal active load-sharing weights minimizing total copper loss sum(P_ll_i * (S_i/S_rated_i)^2).

    Lagrange optimality yields S_i proportional to S_rated_i^2 / P_ll_i.
    Falls back to thermal-equalized weights if any unit has zero load loss.
    """
    if any(u.load_loss_kw <= 0.0 for u in units):
        return _thermal_equalized_weights(units)
    conductances = tuple((u.rated_mva * u.rated_mva) / u.load_loss_kw for u in units)
    total_g = math.fsum(conductances)
    return tuple(g / total_g for g in conductances)


def _effective_firm_mva(
    units: Sequence[_TransformerSpec],
    weights: Sequence[float],
) -> float:
    """Maximum substation MVA before any transformer exceeds K_i = 1.0 p.u."""
    return min(u.rated_mva / w for u, w in zip(units, weights, strict=True) if w > 0.0)


def _compute_transformer_losses_mwh(
    units: Sequence[_TransformerSpec],
    weights: Sequence[float],
    load_mva: Sequence[float],
    dt_hours: float,
) -> float:
    """Compute total electrical losses (no-load + copper) in MWh across parallel units."""
    terms: list[float] = []
    n_steps = len(load_mva)
    sum_s2 = math.fsum(s * s for s in load_mva)
    for u, w in zip(units, weights, strict=True):
        nll_mwh = (u.no_load_loss_kw * 1e-3) * n_steps * dt_hours
        coeff = (w / u.rated_mva) ** 2
        ll_mwh = (u.load_loss_kw * 1e-3) * coeff * sum_s2 * dt_hours
        terms.append(nll_mwh)
        terms.append(ll_mwh)
    return math.fsum(terms)


def compute_parallel_load_sharing(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute passive impedance-based and active optimal load sharing across parallel transformers.

    Args:
        payload: Mapping containing:
            - ``transformers``: sequence of transformer specs (``id``, ``rated_mva``,
              ``impedance_pu``, optional cooling/loss specs)
            - ``substation_load_mva``: scalar or sequence of apparent power demand (MVA >= 0)
            - ``dt_hours``: step duration in hours (default 1.0)
            - ``include_timeseries``: bool (default True)

    Returns:
        Dictionary comparing passive impedance sharing, optimal active thermal
        equalization, and optimal minimum-loss dispatch, including mismatch derating,
        per-unit shares, peak load factors, and electrical losses.
    """
    data = _require_mapping(payload, "payload")
    units = _parse_transformers(data.get("transformers"))
    dt_hours = _require_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    include_timeseries = _require_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )

    raw_load = data.get("substation_load_mva")
    load_mva: tuple[float, ...]
    if isinstance(raw_load, (int, float)) and not isinstance(raw_load, bool):
        load_mva = (_require_float(raw_load, "substation_load_mva", min_value=0.0),)
    else:
        load_mva = _require_float_sequence(
            raw_load, "substation_load_mva", min_value=0.0
        )

    total_rated_mva = math.fsum(u.rated_mva for u in units)
    peak_load_mva = max(load_mva)

    w_imp = _impedance_weights(units)
    w_therm = _thermal_equalized_weights(units)
    w_loss = _minimum_loss_weights(units)

    eff_imp_mva = _effective_firm_mva(units, w_imp)
    eff_therm_mva = _effective_firm_mva(units, w_therm)
    eff_loss_mva = _effective_firm_mva(units, w_loss)

    mismatch_derating_mva = max(0.0, total_rated_mva - eff_imp_mva)
    mismatch_derating_pct = (
        (mismatch_derating_mva / total_rated_mva) * 100.0
        if total_rated_mva > 0.0
        else 0.0
    )

    losses_imp_mwh = _compute_transformer_losses_mwh(units, w_imp, load_mva, dt_hours)
    losses_therm_mwh = _compute_transformer_losses_mwh(
        units, w_therm, load_mva, dt_hours
    )
    losses_loss_mwh = _compute_transformer_losses_mwh(units, w_loss, load_mva, dt_hours)

    def _unit_entries(weights: Sequence[float]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for u, w in zip(units, weights, strict=True):
            peak_unit_mva = w * peak_load_mva
            peak_k = peak_unit_mva / u.rated_mva
            entry: dict[str, Any] = {
                "id": u.transformer_id,
                "rated_mva": u.rated_mva,
                "impedance_pu": u.impedance_pu,
                "load_share_fraction": w,
                "peak_load_mva": peak_unit_mva,
                "peak_load_factor": peak_k,
            }
            if include_timeseries:
                entry["load_mva"] = [w * s for s in load_mva]
                entry["load_factor"] = [(w * s) / u.rated_mva for s in load_mva]
            entries.append(entry)
        return entries

    # Identify limiting unit under passive impedance sharing
    limiting_idx = max(
        range(len(units)),
        key=lambda i: (w_imp[i] / units[i].rated_mva, -i),
    )

    return {
        "transformer_count": len(units),
        "total_nameplate_mva": total_rated_mva,
        "peak_substation_mva": peak_load_mva,
        "impedance_sharing": {
            "effective_firm_mva": eff_imp_mva,
            "mismatch_derating_mva": mismatch_derating_mva,
            "mismatch_derating_pct": mismatch_derating_pct,
            "limiting_transformer_id": units[limiting_idx].transformer_id,
            "total_losses_mwh": losses_imp_mwh,
            "units": _unit_entries(w_imp),
        },
        "optimal_thermal_reconfiguration": {
            "effective_firm_mva": eff_therm_mva,
            "recovered_capacity_mva": max(0.0, eff_therm_mva - eff_imp_mva),
            "total_losses_mwh": losses_therm_mwh,
            "units": _unit_entries(w_therm),
        },
        "optimal_loss_reconfiguration": {
            "effective_firm_mva": eff_loss_mva,
            "total_losses_mwh": losses_loss_mwh,
            "loss_savings_vs_impedance_mwh": losses_imp_mwh - losses_loss_mwh,
            "units": _unit_entries(w_loss),
        },
    }


def _select_weights(
    units: Sequence[_TransformerSpec],
    sharing_mode: SharingMode,
) -> tuple[float, ...]:
    if sharing_mode == "impedance":
        return _impedance_weights(units)
    if sharing_mode == "optimal_thermal":
        return _thermal_equalized_weights(units)
    return _minimum_loss_weights(units)


def _evaluate_fleet_thermal(
    units: Sequence[_TransformerSpec],
    weights: Sequence[float],
    load_mva: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
    compute_aging: bool = True,
) -> tuple[
    bool, float, float, float, list[tuple[_TransformerSpec, _ThermalRunSummary]]
]:
    """Evaluate IEC 60076-7 thermal behavior of an active transformer set."""
    hs_limit = (
        limits["long_term_emergency_hot_spot_c"]
        if is_emergency
        else limits["normal_cyclic_hot_spot_c"]
    )
    to_limit = (
        limits["long_term_emergency_top_oil_c"]
        if is_emergency
        else limits["normal_cyclic_top_oil_c"]
    )
    k_limit = (
        limits["long_term_emergency_load_factor"]
        if is_emergency
        else limits["normal_cyclic_load_factor"]
    )

    worst_hs = -math.inf
    worst_to = -math.inf
    worst_k = 0.0
    compliant = True
    per_unit: list[tuple[_TransformerSpec, _ThermalRunSummary]] = []

    for u, w in zip(units, weights, strict=True):
        scale = w / u.rated_mva
        k_seq = tuple(s * scale for s in load_mva)
        init_o, init_h1, init_h2 = _steady_state_iec(
            k_seq[0], ambient_temps[0], u.thermal
        )
        summary, *_ = _run_iec_thermal_core(
            load_factors=k_seq,
            ambient_temps=ambient_temps,
            dt_hours=dt_hours,
            params=u.thermal,
            insulation_type=u.insulation_type,
            init_top_oil_c=init_o,
            init_delta_h1_k=init_h1,
            init_delta_h2_k=init_h2,
            record_series=False,
            compute_aging=compute_aging,
        )
        per_unit.append((u, summary))
        if summary.peak_hot_spot_c > worst_hs:
            worst_hs = summary.peak_hot_spot_c
        if summary.peak_top_oil_c > worst_to:
            worst_to = summary.peak_top_oil_c
        if summary.peak_load_factor > worst_k:
            worst_k = summary.peak_load_factor
        if (
            summary.peak_hot_spot_c > hs_limit
            or summary.peak_top_oil_c > to_limit
            or summary.peak_load_factor > k_limit
        ):
            compliant = False

    return compliant, worst_hs, worst_to, worst_k, per_unit


def _all_contingencies_compliant(
    active_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    load_mva: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
) -> bool:
    """Return True iff every active transformer set in active_sets is IEC-compliant."""
    for units, weights in active_sets:
        ok, *_ = _evaluate_fleet_thermal(
            units,
            weights,
            load_mva,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
            compute_aging=False,
        )
        if not ok:
            return False
    return True


def _bisect_scaling_headroom(
    active_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    load_mva: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
) -> float:
    """Find max uniform scaling factor alpha >= 0 keeping all sets IEC-compliant."""
    peak_s = max(load_mva)
    if peak_s <= 0.0:
        return math.inf

    # Check if zero load itself is compliant (could fail only if ambient > limit)
    zero_load = (0.0,) * len(load_mva)
    if not _all_contingencies_compliant(
        active_sets,
        zero_load,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        return 0.0

    lo = 0.0
    # Upper bound from hard load-factor limit across all active sets
    k_limit = (
        limits["long_term_emergency_load_factor"]
        if is_emergency
        else limits["normal_cyclic_load_factor"]
    )
    max_k_at_1 = max(
        (w * peak_s) / u.rated_mva
        for units, weights in active_sets
        for u, w in zip(units, weights, strict=True)
    )
    hi = (k_limit / max_k_at_1) * 1.05 if max_k_at_1 > 0.0 else 10.0
    # Ensure hi is strictly non-compliant
    while _all_contingencies_compliant(
        active_sets,
        tuple(s * hi for s in load_mva),
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        lo = hi
        hi *= 2.0
        if hi > 1e4:
            return hi

    for _ in range(42):
        mid = 0.5 * (lo + hi)
        scaled = tuple(s * mid for s in load_mva)
        if _all_contingencies_compliant(
            active_sets,
            scaled,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        ):
            lo = mid
        else:
            hi = mid
    return lo


def _bisect_continuous_mva_rating(
    active_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    ambient_temps: Sequence[float],
    dt_hours: float,
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
) -> float:
    """Find max constant apparent power S_cont >= 0 keeping all sets IEC-compliant."""
    n_steps = len(ambient_temps)
    zero_load = (0.0,) * n_steps
    if not _all_contingencies_compliant(
        active_sets,
        zero_load,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        return 0.0

    k_limit = (
        limits["long_term_emergency_load_factor"]
        if is_emergency
        else limits["normal_cyclic_load_factor"]
    )
    max_ratio = max(
        w / u.rated_mva
        for units, weights in active_sets
        for u, w in zip(units, weights, strict=True)
    )
    hi = (k_limit / max_ratio) * 1.05 if max_ratio > 0.0 else 10.0
    lo = 0.0
    while _all_contingencies_compliant(
        active_sets,
        (hi,) * n_steps,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        lo = hi
        hi *= 2.0
        if hi > 1e6:
            return hi

    for _ in range(44):
        mid = 0.5 * (lo + hi)
        if _all_contingencies_compliant(
            active_sets,
            (mid,) * n_steps,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        ):
            lo = mid
        else:
            hi = mid
    return lo


def _bisect_clipped_mva_ceiling(
    active_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    load_mva: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
) -> float:
    """Find max clipped MVA ceiling S_cap such that min(S(t), S_cap) is IEC-compliant."""
    peak_s = max(load_mva)
    if peak_s <= 0.0:
        return _bisect_continuous_mva_rating(
            active_sets,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        )

    # If already compliant at full peak_s, return the steady-state/scaled firm MVA ceiling
    # so downstream BESS dispatch knows the exact headroom ceiling above current peaks.
    if _all_contingencies_compliant(
        active_sets,
        load_mva,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        alpha = _bisect_scaling_headroom(
            active_sets,
            load_mva,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        )
        return peak_s * alpha

    zero_load = (0.0,) * len(load_mva)
    if not _all_contingencies_compliant(
        active_sets,
        zero_load,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        return 0.0

    lo = 0.0
    hi = peak_s
    for _ in range(42):
        mid = 0.5 * (lo + hi)
        clipped = tuple(mid if s > mid else s for s in load_mva)
        if _all_contingencies_compliant(
            active_sets,
            clipped,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        ):
            lo = mid
        else:
            hi = mid
    return lo


def _resolve_load_pq_s(
    data: Mapping[str, Any],
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...], float | None]:
    """Parse active power P(t), reactive power Q(t), and apparent power S(t).

    Returns (load_mw, reactive_mvar, load_mva, constant_power_factor_or_none).
    If ``reactive_mvar`` is omitted, ``power_factor`` (default 0.95) is used so that
    Q(t) = |P(t)| * tan(arccos(pf)) and S(t) = |P(t)| / pf.
    """
    load_mw = _require_float_sequence(data.get("load_mw"), "load_mw")
    n_steps = len(load_mw)
    if "reactive_mvar" in data and data["reactive_mvar"] is not None:
        reactive_mvar = _require_float_sequence(
            data["reactive_mvar"], "reactive_mvar", expected_len=n_steps
        )
        load_mva = tuple(
            math.hypot(p, q) for p, q in zip(load_mw, reactive_mvar, strict=True)
        )
        return load_mw, reactive_mvar, load_mva, None

    pf = _require_float(
        data.get("power_factor", 0.95),
        "power_factor",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    tan_phi = math.sqrt(max(0.0, 1.0 - pf * pf)) / pf
    reactive_mvar = tuple(abs(p) * tan_phi for p in load_mw)
    load_mva = tuple(abs(p) / pf for p in load_mw)
    return load_mw, reactive_mvar, load_mva, pf


def _active_power_ceiling_from_mva(
    mva_ceiling: float,
    reactive_mvar: Sequence[float],
    constant_pf: float | None,
    *,
    bess_unity_pf: bool = True,
) -> tuple[float, ...]:
    """Convert substation MVA ceiling into per-step active power ceiling P_ceil(t) (MW)."""
    if not bess_unity_pf and constant_pf is not None:
        p_cap = mva_ceiling * constant_pf
        return (p_cap,) * len(reactive_mvar)
    s2 = mva_ceiling * mva_ceiling
    return tuple(math.sqrt(max(0.0, s2 - q * q)) for q in reactive_mvar)


def _compute_peak_shaving_requirements(
    load_mw: Sequence[float],
    p_ceil_mw: Sequence[float],
    dt_hours: float,
) -> dict[str, float]:
    """Compute required peak-shaving MW, MWh, and max continuous event MWh."""
    excess = [max(0.0, abs(p) - cap) for p, cap in zip(load_mw, p_ceil_mw, strict=True)]
    req_mw = max(excess) if excess else 0.0
    req_mwh = math.fsum(excess) * dt_hours

    # Max contiguous overload event energy (critical for BESS energy sizing)
    max_event_mwh = 0.0
    cur_event_terms: list[float] = []
    overload_steps = 0
    for ex in excess:
        if ex > 0.0:
            overload_steps += 1
            cur_event_terms.append(ex * dt_hours)
        else:
            if cur_event_terms:
                ev = math.fsum(cur_event_terms)
                if ev > max_event_mwh:
                    max_event_mwh = ev
                cur_event_terms = []
    if cur_event_terms:
        ev = math.fsum(cur_event_terms)
        if ev > max_event_mwh:
            max_event_mwh = ev

    return {
        "required_peak_shaving_mw": req_mw,
        "required_peak_shaving_mwh": req_mwh,
        "max_single_event_shaving_mwh": max_event_mwh,
        "overload_hours": overload_steps * dt_hours,
    }


def analyze_n_minus_1_contingency(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run N-0 and full N-1 worst-unit outage IEC 60076-7 contingency analysis.

    Args:
        payload: Mapping containing:
            - ``transformers``: sequence of substation transformer specs
            - ``load_mw``: sequence of substation net active power (MW)
            - optional ``reactive_mvar`` (sequence, MVAr) or ``power_factor`` (default 0.95)
            - ``ambient_temp_c``: scalar or sequence (deg C; default 20.0)
            - ``dt_hours``: step duration in hours (default 1.0)
            - ``sharing_mode``: ``"impedance"`` (default) | ``"optimal_thermal"`` | ``"optimal_loss"``
            - optional ``thermal_limits`` overrides

    Returns:
        Dictionary with N-0 thermal results, per-outage N-1 contingency results,
        worst-unit outage identification, emergency thermal headroom (deg C and MVA),
        exact IEC-compliant MVA ceiling, and required peak-shaving MW/MWh.
    """
    data = _require_mapping(payload, "payload")
    units = _parse_transformers(data.get("transformers"))
    load_mw, reactive_mvar, load_mva, const_pf = _resolve_load_pq_s(data)
    n_steps = len(load_mw)
    ambient_temps = _broadcast_float_sequence(
        data.get("ambient_temp_c", 20.0),
        "ambient_temp_c",
        n_steps,
        min_value=-100.0,
        max_value=150.0,
        strict_min=True,
        strict_max=True,
    )
    dt_hours = _require_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    raw_sharing = data.get("sharing_mode", "impedance")
    if raw_sharing not in ("impedance", "optimal_thermal", "optimal_loss"):
        raise ValueError(
            f"sharing_mode must be 'impedance', 'optimal_thermal', or 'optimal_loss', got {raw_sharing!r}"
        )
    sharing_mode: SharingMode = raw_sharing
    limits = _parse_limits(data.get("thermal_limits"))
    bess_unity_pf = _require_bool(data.get("bess_unity_pf", True), "bess_unity_pf")

    # N-0 evaluation
    n0_weights = _select_weights(units, sharing_mode)
    n0_ok, n0_hs, n0_to, n0_k, n0_units = _evaluate_fleet_thermal(
        units, n0_weights, load_mva, ambient_temps, dt_hours, limits, is_emergency=False
    )
    n0_alpha = _bisect_scaling_headroom(
        [(units, n0_weights)],
        load_mva,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=False,
    )
    peak_mva = max(load_mva)
    n0_headroom_mva = (
        (n0_alpha - 1.0) * peak_mva if math.isfinite(n0_alpha) else math.inf
    )

    n0_unit_reports = [
        {
            "id": u.transformer_id,
            "load_share_fraction": w,
            "peak_hot_spot_c": s.peak_hot_spot_c,
            "peak_top_oil_c": s.peak_top_oil_c,
            "peak_load_factor": s.peak_load_factor,
            "loss_of_life_hours": s.lol_hours,
            "compliance": _build_compliance_dict(s, limits),
        }
        for (u, s), w in zip(n0_units, n0_weights, strict=True)
    ]

    # N-1 evaluation
    if len(units) < 2:
        n0_ceil_mva = _bisect_clipped_mva_ceiling(
            [(units, n0_weights)],
            load_mva,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=False,
        )
        p_ceil = _active_power_ceiling_from_mva(
            n0_ceil_mva, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
        )
        shaving = _compute_peak_shaving_requirements(load_mw, p_ceil, dt_hours)
        return {
            "sharing_mode": sharing_mode,
            "n_minus_0": {
                "compliant": n0_ok,
                "peak_hot_spot_c": n0_hs,
                "peak_top_oil_c": n0_to,
                "peak_load_factor": n0_k,
                "thermal_headroom_c": limits["normal_cyclic_hot_spot_c"] - n0_hs,
                "thermal_headroom_mva": n0_headroom_mva,
                "compliant_mva_ceiling": n0_ceil_mva,
                "units": n0_unit_reports,
            },
            "n_minus_1": {
                "applicable": False,
                "compliant": False,
                "reason": "Single-transformer substation has zero N-1 redundancy",
                "worst_outage_transformer_id": units[0].transformer_id,
                "contingencies": [],
                "peak_hot_spot_c": None,
                "peak_top_oil_c": None,
                "peak_load_factor": None,
                "emergency_thermal_headroom_c": None,
                "emergency_thermal_headroom_mva": -peak_mva,
                "compliant_mva_ceiling": 0.0,
                "required_peak_shaving_mw": shaving["required_peak_shaving_mw"],
                "required_peak_shaving_mwh": shaving["required_peak_shaving_mwh"],
                "max_single_event_shaving_mwh": shaving["max_single_event_shaving_mwh"],
                "overload_hours": shaving["overload_hours"],
            },
        }

    contingency_reports: list[dict[str, Any]] = []
    n1_sets: list[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]] = []

    hs_limit = limits["long_term_emergency_hot_spot_c"]
    to_limit = limits["long_term_emergency_top_oil_c"]
    k_limit = limits["long_term_emergency_load_factor"]
    worst_idx = 0
    worst_key: tuple[int, float, float, float, float, str] = (
        -1,
        -math.inf,
        -math.inf,
        -math.inf,
        -math.inf,
        "",
    )

    for out_idx, out_unit in enumerate(units):
        surviving = tuple(u for i, u in enumerate(units) if i != out_idx)
        w_surv = _select_weights(surviving, sharing_mode)
        n1_sets.append((surviving, w_surv))
        c_ok, c_hs, c_to, c_k, c_units = _evaluate_fleet_thermal(
            surviving,
            w_surv,
            load_mva,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=True,
        )
        c_eff_mva = _effective_firm_mva(surviving, w_surv)
        contingency_reports.append(
            {
                "outaged_transformer_id": out_unit.transformer_id,
                "surviving_transformer_ids": [u.transformer_id for u in surviving],
                "surviving_effective_firm_mva": c_eff_mva,
                "compliant": c_ok,
                "peak_hot_spot_c": c_hs,
                "peak_top_oil_c": c_to,
                "peak_load_factor": c_k,
                "emergency_thermal_headroom_c": hs_limit - c_hs,
                "surviving_units": [
                    {
                        "id": u.transformer_id,
                        "load_share_fraction": w,
                        "peak_hot_spot_c": s.peak_hot_spot_c,
                        "peak_top_oil_c": s.peak_top_oil_c,
                        "peak_load_factor": s.peak_load_factor,
                        "loss_of_life_hours": s.lol_hours,
                    }
                    for (u, s), w in zip(c_units, w_surv, strict=True)
                ],
            }
        )
        max_limit_breach = max(
            (c_hs - hs_limit) / max(1.0, abs(hs_limit)),
            (c_to - to_limit) / max(1.0, abs(to_limit)),
            (c_k - k_limit) / max(1e-9, abs(k_limit)),
        )
        rank_key = (
            0 if c_ok else 1,
            max_limit_breach,
            c_hs,
            c_k,
            out_unit.rated_mva,
            out_unit.transformer_id,
        )
        if rank_key > worst_key:
            worst_key = rank_key
            worst_idx = out_idx

    worst_report = contingency_reports[worst_idx]
    all_n1_ok = all(bool(c["compliant"]) for c in contingency_reports)
    n1_alpha = _bisect_scaling_headroom(
        n1_sets, load_mva, ambient_temps, dt_hours, limits, is_emergency=True
    )
    n1_headroom_mva = (
        (n1_alpha - 1.0) * peak_mva if math.isfinite(n1_alpha) else math.inf
    )
    n1_ceil_mva = _bisect_clipped_mva_ceiling(
        n1_sets, load_mva, ambient_temps, dt_hours, limits, is_emergency=True
    )
    p_ceil_n1 = _active_power_ceiling_from_mva(
        n1_ceil_mva, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
    )
    shaving_n1 = _compute_peak_shaving_requirements(load_mw, p_ceil_n1, dt_hours)

    return {
        "sharing_mode": sharing_mode,
        "n_minus_0": {
            "compliant": n0_ok,
            "peak_hot_spot_c": n0_hs,
            "peak_top_oil_c": n0_to,
            "peak_load_factor": n0_k,
            "thermal_headroom_c": limits["normal_cyclic_hot_spot_c"] - n0_hs,
            "thermal_headroom_mva": n0_headroom_mva,
            "units": n0_unit_reports,
        },
        "n_minus_1": {
            "applicable": True,
            "compliant": all_n1_ok,
            "worst_outage_transformer_id": worst_report["outaged_transformer_id"],
            "peak_hot_spot_c": worst_report["peak_hot_spot_c"],
            "peak_top_oil_c": worst_report["peak_top_oil_c"],
            "peak_load_factor": worst_report["peak_load_factor"],
            "emergency_thermal_headroom_c": worst_report[
                "emergency_thermal_headroom_c"
            ],
            "emergency_thermal_headroom_mva": n1_headroom_mva,
            "compliant_mva_ceiling": n1_ceil_mva,
            "required_peak_shaving_mw": shaving_n1["required_peak_shaving_mw"],
            "required_peak_shaving_mwh": shaving_n1["required_peak_shaving_mwh"],
            "max_single_event_shaving_mwh": shaving_n1["max_single_event_shaving_mwh"],
            "overload_hours": shaving_n1["overload_hours"],
            "contingencies": contingency_reports,
        },
    }


# ---------------------------------------------------------------------------
# 3. Exact O(T log T) Two-Heap Convex Piecewise-Linear Bellman DP (Slope Trick)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _StepCostModel:
    """Exact convex piecewise-linear single-step cost g_t(delta_e) for step t.

    Each segment is (slope_eur_per_mwh, width_mwh) sorted by non-decreasing slope,
    spanning [de_min_mwh, de_max_mwh].
    """

    de_min_mwh: float
    de_max_mwh: float
    segments: tuple[tuple[float, float], ...]
    alpha_waste: float
    lower_lines: tuple[tuple[float, float], ...]
    upper_lines: tuple[tuple[float, float], ...]


def _build_step_cost_model(
    price_eur_per_mwh: float,
    load_mw: float,
    net_min_mw: float,
    net_max_mw: float,
    dt_hours: float,
    bess: _BessSpec,
) -> _StepCostModel | None:
    """Construct exact convex piecewise-linear g_t(delta_e) for one timestep.

    Returns None if the step has no feasible (p_charge, p_discharge) satisfying
    inverter ratings and substation net power bounds [net_min_mw, net_max_mw].
    """
    u_min = net_min_mw - load_mw
    u_max = net_max_mw - load_mw
    if u_min > u_max + 1e-12:
        return None

    eta_c = bess.charge_efficiency
    eta_d = bess.discharge_efficiency
    p_c_max = bess.max_charge_mw
    p_d_max = bess.max_discharge_mw
    inv_eta_c = 1.0 / eta_c
    inv_eta_cd = 1.0 / (eta_c * eta_d)
    beta = inv_eta_cd - 1.0

    # Lower bounds on p_d as linear functions a_i * r + b_i
    lower_lines_list: list[tuple[float, float]] = [
        (0.0, 0.0),
        (-eta_d, 0.0),
    ]
    # Upper bounds on p_d as linear functions c_j * r + d_j
    upper_lines_list: list[tuple[float, float]] = [
        (0.0, p_d_max),
        (-eta_d, eta_d * eta_c * p_c_max),
    ]

    r_min = -p_d_max / eta_d
    r_max = eta_c * p_c_max

    if beta > 1e-14:
        inv_beta = 1.0 / beta
        lower_lines_list.append((-inv_eta_c * inv_beta, u_min * inv_beta))
        upper_lines_list.append((-inv_eta_c * inv_beta, u_max * inv_beta))
    else:
        # Lossless battery (eta_c = eta_d = 1): p_c - p_d = r directly
        r_min = max(r_min, u_min)
        r_max = min(r_max, u_max)

    lower_lines = tuple(lower_lines_list)
    upper_lines = tuple(upper_lines_list)

    # Intersect every L_i(r) <= U_j(r) to obtain exact feasible [r_min, r_max]
    for a_i, b_i in lower_lines:
        for c_j, d_j in upper_lines:
            diff_slope = a_i - c_j
            rhs = d_j - b_i
            if abs(diff_slope) <= 1e-14:
                if rhs < -1e-11:
                    return None
            elif diff_slope > 0.0:
                bound = rhs / diff_slope
                if bound < r_max:
                    r_max = bound
            else:
                bound = rhs / diff_slope
                if bound > r_min:
                    r_min = bound

    if r_min > r_max + 1e-11:
        return None
    if r_min > r_max:
        mid_r = 0.5 * (r_min + r_max)
        r_min = mid_r
        r_max = mid_r

    alpha_waste = (
        price_eur_per_mwh * beta
        + bess.charge_degradation_eur_per_mwh * inv_eta_cd
        + bess.discharge_degradation_eur_per_mwh
    )
    base_slope = (price_eur_per_mwh + bess.charge_degradation_eur_per_mwh) * inv_eta_c

    de_min = r_min * dt_hours
    de_max = r_max * dt_hours
    if de_max - de_min <= 1e-13:
        return _StepCostModel(
            de_min_mwh=de_min,
            de_max_mwh=de_min,
            segments=(),
            alpha_waste=alpha_waste,
            lower_lines=lower_lines,
            upper_lines=upper_lines,
        )

    # Active envelope lines: upper envelope of lower_lines if alpha_waste >= 0,
    # lower envelope of upper_lines if alpha_waste < 0.
    active_lines = lower_lines if alpha_waste >= 0.0 else upper_lines
    pts: list[float] = [r_min, r_max]
    n_lines = len(active_lines)
    for i in range(n_lines):
        a1, b1 = active_lines[i]
        for j in range(i + 1, n_lines):
            a2, b2 = active_lines[j]
            denom = a1 - a2
            if abs(denom) > 1e-14:
                r_int = (b2 - b1) / denom
                if r_min + 1e-13 < r_int < r_max - 1e-13:
                    pts.append(r_int)
    pts.sort()

    # Deduplicate breakpoints
    dedup: list[float] = [pts[0]]
    for pt in pts[1:]:
        if pt - dedup[-1] > 1e-13:
            dedup.append(pt)
    if dedup[-1] != r_max:
        dedup[-1] = r_max

    raw_segs: list[tuple[float, float]] = []
    for k in range(len(dedup) - 1):
        r_lo = dedup[k]
        r_hi = dedup[k + 1]
        r_mid = 0.5 * (r_lo + r_hi)
        if alpha_waste >= 0.0:
            best_slope_line = max(active_lines, key=lambda ln: ln[0] * r_mid + ln[1])[0]
        else:
            best_slope_line = min(active_lines, key=lambda ln: ln[0] * r_mid + ln[1])[0]
        seg_slope = base_slope + alpha_waste * best_slope_line
        seg_width = (r_hi - r_lo) * dt_hours
        if seg_width > 0.0:
            if raw_segs and abs(seg_slope - raw_segs[-1][0]) <= 1e-12 * max(
                1.0, abs(seg_slope), abs(raw_segs[-1][0])
            ):
                prev_s, prev_w = raw_segs[-1]
                raw_segs[-1] = (prev_s, prev_w + seg_width)
            else:
                raw_segs.append((seg_slope, seg_width))

    # Renormalize segment widths to match exact de_max - de_min
    total_w = math.fsum(w for _, w in raw_segs)
    target_w = de_max - de_min
    if raw_segs and abs(total_w - target_w) > 0.0:
        last_s, last_w = raw_segs[-1]
        adj_w = max(0.0, last_w + (target_w - total_w))
        raw_segs[-1] = (last_s, adj_w)

    return _StepCostModel(
        de_min_mwh=de_min,
        de_max_mwh=de_max,
        segments=tuple(raw_segs),
        alpha_waste=alpha_waste,
        lower_lines=lower_lines,
        upper_lines=upper_lines,
    )


def _recover_step_power(
    de_mwh: float,
    dt_hours: float,
    bess: _BessSpec,
    model: _StepCostModel,
) -> tuple[float, float]:
    """Recover exact optimal (p_charge_mw, p_discharge_mw) from optimal delta_e."""
    r = de_mwh / dt_hours
    p_d_lo = max(a * r + b for a, b in model.lower_lines)
    p_d_hi = min(c * r + d for c, d in model.upper_lines)
    if p_d_lo > p_d_hi:
        p_d = 0.5 * (p_d_lo + p_d_hi)
    elif model.alpha_waste >= 0.0:
        p_d = p_d_lo
    else:
        p_d = p_d_hi
    p_d = min(bess.max_discharge_mw, max(0.0, p_d))
    p_c = (r + p_d / bess.discharge_efficiency) / bess.charge_efficiency
    p_c = min(bess.max_charge_mw, max(0.0, p_c))
    return p_c, p_d


def _action_interval_for_slope(
    model: _StepCostModel,
    mu: float,
) -> tuple[float, float]:
    """Return optimal delta_e interval [d_lo, d_hi] = argmin (g_t(de) - mu * de)."""
    if not model.segments:
        return model.de_min_mwh, model.de_max_mwh

    x = model.de_min_mwh
    d_lo: float | None = None
    d_hi = model.de_min_mwh
    for slope, width in model.segments:
        tol = 1e-10 * max(1.0, abs(slope), abs(mu))
        if mu > slope + tol:
            x += width
            d_hi = x
        elif abs(mu - slope) <= tol:
            if d_lo is None:
                d_lo = x
            x += width
            d_hi = x
        else:
            if d_lo is None:
                d_lo = x
                d_hi = x
            break
    if d_lo is None:
        d_lo = model.de_max_mwh
        d_hi = model.de_max_mwh
    return d_lo, min(model.de_max_mwh, d_hi)


class _SlopeTrickDeque:
    """Two-heap double-ended priority queue storing piecewise-linear (slope, width) segments.

    Supports amortized O(log T) insert, pop-left (smallest slopes), pop-right
    (largest slopes), peek-left, peek-right, and periodic lazy-entry compaction
    with exact width renormalization for zero drift over 35,040+ steps.
    """

    def __init__(self) -> None:
        self._min_h: list[tuple[float, int]] = []
        self._max_h: list[tuple[float, int]] = []
        self._widths: list[float] = []
        self._slopes: list[float] = []
        self._live_count: int = 0
        self.total_width: float = 0.0

    def push(self, slope: float, width: float) -> None:
        if width <= 0.0:
            return
        sid = len(self._widths)
        self._widths.append(width)
        self._slopes.append(slope)
        heapq.heappush(self._min_h, (slope, sid))
        heapq.heappush(self._max_h, (-slope, sid))
        self._live_count += 1
        self.total_width += width

    def _clean_min(self) -> None:
        widths = self._widths
        min_h = self._min_h
        while min_h and widths[min_h[0][1]] <= 0.0:
            heapq.heappop(min_h)

    def _clean_max(self) -> None:
        widths = self._widths
        max_h = self._max_h
        while max_h and widths[max_h[0][1]] <= 0.0:
            heapq.heappop(max_h)

    def peek_min_slope(self) -> float | None:
        self._clean_min()
        return self._min_h[0][0] if self._min_h else None

    def peek_max_slope(self) -> float | None:
        self._clean_max()
        return -self._max_h[0][0] if self._max_h else None

    def pop_left(self, amount: float) -> float:
        """Consume ``amount`` width from smallest slopes; return last popped slope."""
        rem = amount
        last_slope = -math.inf
        widths = self._widths
        min_h = self._min_h
        while rem > 0.0:
            self._clean_min()
            if not min_h:
                break
            slope, sid = min_h[0]
            w = widths[sid]
            last_slope = slope
            if w <= rem + 1e-15:
                heapq.heappop(min_h)
                widths[sid] = 0.0
                self._live_count -= 1
                self.total_width -= w
                rem -= w
                if rem <= 1e-15:
                    break
            else:
                widths[sid] = w - rem
                self.total_width -= rem
                rem = 0.0
        if self.total_width < 0.0:
            self.total_width = 0.0
        return last_slope

    def pop_right(self, amount: float) -> float:
        """Consume ``amount`` width from largest slopes; return last popped slope."""
        rem = amount
        last_slope = math.inf
        widths = self._widths
        max_h = self._max_h
        while rem > 0.0:
            self._clean_max()
            if not max_h:
                break
            neg_slope, sid = max_h[0]
            slope = -neg_slope
            w = widths[sid]
            last_slope = slope
            if w <= rem + 1e-15:
                heapq.heappop(max_h)
                widths[sid] = 0.0
                self._live_count -= 1
                self.total_width -= w
                rem -= w
                if rem <= 1e-15:
                    break
            else:
                widths[sid] = w - rem
                self.total_width -= rem
                rem = 0.0
        if self.total_width < 0.0:
            self.total_width = 0.0
        return last_slope

    def renormalize(self, target_width: float) -> None:
        """Eliminate accumulated floating-point width drift and compact dead heap entries."""
        if target_width <= 1e-13:
            self._min_h.clear()
            self._max_h.clear()
            self._widths.clear()
            self._slopes.clear()
            self._live_count = 0
            self.total_width = 0.0
            return

        # Compact lazily-deleted entries when dead entries exceed 3x live count
        if len(self._min_h) > 4 * max(16, self._live_count):
            live_segs = [
                (self._slopes[sid], w) for sid, w in enumerate(self._widths) if w > 0.0
            ]
            self._min_h.clear()
            self._max_h.clear()
            self._widths.clear()
            self._slopes.clear()
            self._live_count = 0
            self.total_width = 0.0
            for s, w in live_segs:
                self.push(s, w)

        drift = target_width - self.total_width
        if abs(drift) > 1e-12:
            self._clean_min()
            if self._min_h:
                sid = self._min_h[0][1]
                new_w = self._widths[sid] + drift
                if new_w > 0.0:
                    self._widths[sid] = new_w
                    self.total_width = target_width

    def drain_sorted_segments(self) -> list[tuple[float, float]]:
        """Extract all remaining live segments sorted by non-decreasing slope."""
        out: list[tuple[float, float]] = []
        widths = self._widths
        min_h = self._min_h
        while min_h:
            slope, sid = heapq.heappop(min_h)
            w = widths[sid]
            if w > 0.0:
                widths[sid] = 0.0
                out.append((slope, w))
        return out


@dataclass(frozen=True)
class _BessDispatchCoreResult:
    """Internal result of exact two-heap Slope Trick BESS dispatch."""

    feasible: bool
    infeasibility_reason: str | None
    charge_mw: list[float]
    discharge_mw: list[float]
    net_grid_mw: list[float]
    soc_mwh: list[float]
    shadow_prices_eur_per_mwh: list[float]
    baseline_energy_cost_eur: float
    bess_grid_energy_cost_eur: float
    degradation_cost_eur: float
    total_cost_eur: float
    net_arbitrage_savings_eur: float
    peak_grid_mw_before: float
    peak_grid_mw_after: float
    peak_shaved_mw: float
    total_charge_mwh: float
    total_discharge_mwh: float


def _solve_bess_slope_trick_core(
    load_mw: Sequence[float],
    price_eur_per_mwh: Sequence[float],
    net_min_mw: Sequence[float],
    net_max_mw: Sequence[float],
    dt_hours: float,
    bess: _BessSpec,
    *,
    record_series: bool = True,
) -> _BessDispatchCoreResult:
    """Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick).

    Minimizes sum_t dt * [pi_t * (p_{c,t} - p_{d,t}) + c_{deg,c} p_{c,t} + c_{deg,d} p_{d,t}]
    subject to SoC dynamics, box limits, terminal SoC bounds, and bidirectional
    substation net active power ceilings [net_min_mw[t], net_max_mw[t]].
    """
    n_steps = len(load_mw)
    baseline_cost = math.fsum(
        p * pi * dt_hours for p, pi in zip(load_mw, price_eur_per_mwh, strict=True)
    )
    peak_before = max(abs(p) for p in load_mw)

    def _infeasible(reason: str) -> _BessDispatchCoreResult:
        return _BessDispatchCoreResult(
            feasible=False,
            infeasibility_reason=reason,
            charge_mw=[],
            discharge_mw=[],
            net_grid_mw=[],
            soc_mwh=[],
            shadow_prices_eur_per_mwh=[],
            baseline_energy_cost_eur=baseline_cost,
            bess_grid_energy_cost_eur=math.nan,
            degradation_cost_eur=math.nan,
            total_cost_eur=math.nan,
            net_arbitrage_savings_eur=math.nan,
            peak_grid_mw_before=peak_before,
            peak_grid_mw_after=math.nan,
            peak_shaved_mw=0.0,
            total_charge_mwh=0.0,
            total_discharge_mwh=0.0,
        )

    e_min = bess.soc_min_mwh
    e_max = bess.soc_max_mwh
    a_t = bess.soc_init_mwh
    b_t = bess.soc_init_mwh

    deque = _SlopeTrickDeque()
    models: list[_StepCostModel] = []

    # Per-step dual clamping records for exact backward dual pass
    a_hist: list[float] = [a_t]
    b_hist: list[float] = [b_t]
    s_lo_left_hist: list[float] = []
    s_lo_right_hist: list[float] = []
    s_hi_left_hist: list[float] = []
    s_hi_right_hist: list[float] = []

    # 1. Forward O(T log T) Bellman DP pass
    for t in range(n_steps):
        model = _build_step_cost_model(
            price_eur_per_mwh=price_eur_per_mwh[t],
            load_mw=load_mw[t],
            net_min_mw=net_min_mw[t],
            net_max_mw=net_max_mw[t],
            dt_hours=dt_hours,
            bess=bess,
        )
        if model is None:
            return _infeasible(
                f"Substation ceiling exceeds BESS inverter rating at step {t}"
            )
        models.append(model)

        for seg_slope, seg_width in model.segments:
            deque.push(seg_slope, seg_width)

        a_h = a_t + model.de_min_mwh
        b_h = b_t + model.de_max_mwh

        a_new = max(e_min, a_h)
        b_new = min(e_max, b_h)
        if a_new > b_new + 1e-10:
            return _infeasible(
                f"BESS energy capacity exhausted for substation ceiling at step {t}"
            )
        if a_new > b_new:
            mid_e = min(e_max, max(e_min, 0.5 * (a_new + b_new)))
            a_new = mid_e
            b_new = mid_e

        cut_left = max(0.0, a_new - a_h)
        cut_right = max(0.0, b_h - b_new)

        s_lo_left = deque.pop_left(cut_left) if cut_left > 1e-15 else -math.inf
        s_hi_right = deque.pop_right(cut_right) if cut_right > 1e-15 else math.inf

        target_width = max(0.0, b_new - a_new)
        deque.renormalize(target_width)

        min_rem = deque.peek_min_slope()
        max_rem = deque.peek_max_slope()
        if min_rem is None or max_rem is None:
            s_lo_right = s_hi_right
            s_hi_left = s_lo_left
        else:
            s_lo_right = min_rem
            s_hi_left = max_rem

        a_t = a_new
        b_t = b_new
        a_hist.append(a_t)
        b_hist.append(b_t)
        s_lo_left_hist.append(s_lo_left)
        s_lo_right_hist.append(s_lo_right)
        s_hi_left_hist.append(s_hi_left)
        s_hi_right_hist.append(s_hi_right)

    # 2. Terminal state optimality on [term_lo, term_hi] = [a_T, b_T] intersect [soc_term_min, soc_term_max]
    term_lo = max(a_t, bess.soc_terminal_min_mwh)
    term_hi = min(b_t, bess.soc_terminal_max_mwh)
    if term_lo > term_hi + 1e-10:
        return _infeasible(
            "Terminal SoC bounds are unreachable under substation ceiling"
        )
    if term_lo > term_hi:
        mid_term = 0.5 * (term_lo + term_hi)
        term_lo = mid_term
        term_hi = mid_term

    final_segs = deque.drain_sorted_segments()

    def _terminal_left_right_slopes(x_query: float) -> tuple[float, float]:
        """Return (left_deriv, right_deriv) of V_T at x_query in [a_t, b_t]."""
        if not final_segs or b_t - a_t <= 1e-13:
            return -math.inf, math.inf
        pos = a_t
        tol_x = 1e-11 * max(1.0, bess.energy_capacity_mwh)
        s_left = -math.inf
        s_right = math.inf
        for idx, (sl, w) in enumerate(final_segs):
            nxt = pos + w
            if idx == len(final_segs) - 1:
                nxt = b_t
            if x_query < pos - tol_x:
                s_right = sl
                break
            if abs(x_query - pos) <= tol_x:
                s_right = sl
                break
            if pos + tol_x < x_query < nxt - tol_x:
                return sl, sl
            if abs(x_query - nxt) <= tol_x:
                s_left = sl
                if idx + 1 < len(final_segs):
                    s_right = final_segs[idx + 1][0]
                else:
                    s_right = math.inf
                return s_left, s_right
            s_left = sl
            pos = nxt
        return s_left, s_right

    sl_lo, sr_lo = _terminal_left_right_slopes(term_lo)
    sl_hi, sr_hi = _terminal_left_right_slopes(term_hi)

    if sr_lo > 0.0:
        e_term_lo = term_lo
        e_term_hi = term_lo
        lambda_term = max(0.0, sl_lo)
    elif sl_hi < 0.0:
        e_term_lo = term_hi
        e_term_hi = term_hi
        lambda_term = min(0.0, sr_hi)
    else:
        # 0 lies in the subdifferential somewhere inside [term_lo, term_hi]
        lambda_term = 0.0
        pos = a_t
        zero_lo: float | None = None
        zero_hi: float | None = None
        for idx, (sl, w) in enumerate(final_segs):
            nxt = b_t if idx == len(final_segs) - 1 else pos + w
            if sl < -1e-12:
                pos = nxt
                continue
            if abs(sl) <= 1e-12:
                seg_lo = max(pos, term_lo)
                seg_hi = min(nxt, term_hi)
                if seg_lo <= seg_hi + 1e-11:
                    if zero_lo is None:
                        zero_lo = seg_lo
                    zero_hi = seg_hi
                pos = nxt
                continue
            # First strictly positive slope: optimal point is pos (clamped)
            if zero_lo is None:
                pt = min(term_hi, max(term_lo, pos))
                zero_lo = pt
                zero_hi = pt
            break
        if zero_lo is None or zero_hi is None:
            e_term_lo = term_hi
            e_term_hi = term_hi
        else:
            e_term_lo = max(term_lo, zero_lo)
            e_term_hi = min(term_hi, max(e_term_lo, zero_hi))

    # 3. Backward O(T) exact dual pass: recover optimal shadow prices mu_t* and pinned states
    mu_star: list[float] = [0.0] * n_steps
    state_lo: list[float] = [0.0] * (n_steps + 1)
    state_hi: list[float] = [0.0] * (n_steps + 1)
    state_lo[0] = bess.soc_init_mwh
    state_hi[0] = bess.soc_init_mwh
    state_lo[n_steps] = e_term_lo
    state_hi[n_steps] = e_term_hi

    mu_next = lambda_term
    for t in range(n_steps - 1, -1, -1):
        s_lo_l = s_lo_left_hist[t]
        s_lo_r = s_lo_right_hist[t]
        s_hi_l = s_hi_left_hist[t]
        s_hi_r = s_hi_right_hist[t]

        if t < n_steps - 1:
            a_next = a_hist[t + 1]
            b_next = b_hist[t + 1]
            tol_mu = 1e-10 * max(1.0, abs(mu_next))
            if b_next - a_next <= 1e-12:
                state_lo[t + 1] = a_next
                state_hi[t + 1] = a_next
            elif mu_next < s_lo_r - tol_mu:
                state_lo[t + 1] = a_next
                state_hi[t + 1] = a_next
            elif mu_next > s_hi_l + tol_mu:
                state_lo[t + 1] = b_next
                state_hi[t + 1] = b_next
            else:
                state_lo[t + 1] = a_next
                state_hi[t + 1] = b_next

        # Project mu_next into [s_lo_l, s_hi_r] (the exact subdifferential range of h_t)
        mu_cur = mu_next
        if mu_cur < s_lo_l:
            mu_cur = s_lo_l
        if mu_cur > s_hi_r:
            mu_cur = s_hi_r
        mu_star[t] = mu_cur
        mu_next = mu_cur

    # 4. Forward O(T) KKT reachability intersection + Backward O(T) primal extraction
    d_lo_arr: list[float] = [0.0] * n_steps
    d_hi_arr: list[float] = [0.0] * n_steps
    fwd_lo: list[float] = [0.0] * (n_steps + 1)
    fwd_hi: list[float] = [0.0] * (n_steps + 1)
    fwd_lo[0] = bess.soc_init_mwh
    fwd_hi[0] = bess.soc_init_mwh

    for t in range(n_steps):
        d_lo, d_hi = _action_interval_for_slope(models[t], mu_star[t])
        d_lo_arr[t] = d_lo
        d_hi_arr[t] = d_hi

        next_lo = max(state_lo[t + 1], fwd_lo[t] + d_lo)
        next_hi = min(state_hi[t + 1], fwd_hi[t] + d_hi)
        if next_lo > next_hi:
            mid_s = min(b_hist[t + 1], max(a_hist[t + 1], 0.5 * (next_lo + next_hi)))
            next_lo = mid_s
            next_hi = mid_s
        fwd_lo[t + 1] = next_lo
        fwd_hi[t + 1] = next_hi

    soc_star: list[float] = [0.0] * (n_steps + 1)
    soc_star[n_steps] = fwd_lo[n_steps]
    for t in range(n_steps - 1, -1, -1):
        req_lo = max(fwd_lo[t], soc_star[t + 1] - d_hi_arr[t])
        req_hi = min(fwd_hi[t], soc_star[t + 1] - d_lo_arr[t])
        if req_lo > req_hi:
            val = min(fwd_hi[t], max(fwd_lo[t], 0.5 * (req_lo + req_hi)))
        else:
            val = req_lo
        soc_star[t] = val
    soc_star[0] = bess.soc_init_mwh

    # 5. Recover exact primal powers & exact fsum costs
    charge_mw: list[float] = []
    discharge_mw: list[float] = []
    net_grid_mw: list[float] = []
    grid_cost_terms: list[float] = []
    deg_cost_terms: list[float] = []
    ch_energy_terms: list[float] = []
    dis_energy_terms: list[float] = []
    peak_after = 0.0

    for t in range(n_steps):
        de = soc_star[t + 1] - soc_star[t]
        p_c, p_d = _recover_step_power(de, dt_hours, bess, models[t])
        p_net = load_mw[t] + p_c - p_d
        abs_net = abs(p_net)
        if abs_net > peak_after:
            peak_after = abs_net

        grid_cost_terms.append(p_net * price_eur_per_mwh[t] * dt_hours)
        deg_cost_terms.append(
            (
                bess.charge_degradation_eur_per_mwh * p_c
                + bess.discharge_degradation_eur_per_mwh * p_d
            )
            * dt_hours
        )
        ch_energy_terms.append(p_c * dt_hours)
        dis_energy_terms.append(p_d * dt_hours)

        if record_series:
            charge_mw.append(p_c)
            discharge_mw.append(p_d)
            net_grid_mw.append(p_net)

    bess_grid_cost = math.fsum(grid_cost_terms)
    deg_cost = math.fsum(deg_cost_terms)
    total_cost = bess_grid_cost + deg_cost
    arb_savings = baseline_cost - total_cost

    return _BessDispatchCoreResult(
        feasible=True,
        infeasibility_reason=None,
        charge_mw=charge_mw,
        discharge_mw=discharge_mw,
        net_grid_mw=net_grid_mw,
        soc_mwh=soc_star if record_series else [],
        shadow_prices_eur_per_mwh=mu_star if record_series else [],
        baseline_energy_cost_eur=baseline_cost,
        bess_grid_energy_cost_eur=bess_grid_cost,
        degradation_cost_eur=deg_cost,
        total_cost_eur=total_cost,
        net_arbitrage_savings_eur=arb_savings,
        peak_grid_mw_before=peak_before,
        peak_grid_mw_after=peak_after,
        peak_shaved_mw=max(0.0, peak_before - peak_after),
        total_charge_mwh=math.fsum(ch_energy_terms),
        total_discharge_mwh=math.fsum(dis_energy_terms),
    )


def solve_substation_bess_peak_shaving(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact substation BESS peak-shaving & tariff arbitrage via O(T log T) Slope Trick.

    Args:
        payload: Mapping containing:
            - ``load_mw``: sequence of substation active load (MW; negative = PV export)
            - ``price_eur_per_mwh``: scalar or sequence of electricity tariff (EUR/MWh;
              negative prices supported)
            - ``bess``: BESS parameter mapping (``energy_capacity_mwh``, ``max_power_mw`` or
              ``max_charge_mw``/``max_discharge_mw``, efficiencies, SoC bounds, degradation)
            - ``substation_ceiling_mw``: optional scalar or sequence >= 0 (symmetric +/- limit),
              OR explicit ``net_min_mw`` / ``net_max_mw`` bounds
            - ``dt_hours``: step duration in hours (default 1.0)
            - ``include_timeseries``: bool (default True)

    Returns:
        Dictionary with feasibility status, optimal dispatch time-series, shadow prices,
        exact cost breakdown, baseline comparison, and peak-shaving KPIs.
    """
    data = _require_mapping(payload, "payload")
    load_mw = _require_float_sequence(data.get("load_mw"), "load_mw")
    n_steps = len(load_mw)
    dt_hours = _require_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    prices = _broadcast_float_sequence(
        data.get("price_eur_per_mwh", 0.0), "price_eur_per_mwh", n_steps
    )
    bess = _parse_bess_spec(_require_mapping(data.get("bess"), "bess"))
    include_timeseries = _require_bool(
        data.get("include_timeseries", True), "include_timeseries"
    )

    if "substation_ceiling_mw" in data and data["substation_ceiling_mw"] is not None:
        ceil_seq = _broadcast_float_sequence(
            data["substation_ceiling_mw"],
            "substation_ceiling_mw",
            n_steps,
            min_value=0.0,
        )
        net_max_mw = ceil_seq
        net_min_mw = tuple(-c for c in ceil_seq)
    else:
        default_bound = (
            max(abs(p) for p in load_mw)
            + max(bess.max_charge_mw, bess.max_discharge_mw)
            + 1e6
        )
        raw_max = data.get("net_max_mw", default_bound)
        raw_min = data.get("net_min_mw", -default_bound)
        net_max_mw = _broadcast_float_sequence(raw_max, "net_max_mw", n_steps)
        net_min_mw = _broadcast_float_sequence(raw_min, "net_min_mw", n_steps)
        for idx, (lo_v, hi_v) in enumerate(zip(net_min_mw, net_max_mw, strict=True)):
            if lo_v > hi_v:
                raise ValueError(
                    f"net_min_mw[{idx}] ({lo_v}) must be <= net_max_mw[{idx}] ({hi_v})"
                )

    res = _solve_bess_slope_trick_core(
        load_mw=load_mw,
        price_eur_per_mwh=prices,
        net_min_mw=net_min_mw,
        net_max_mw=net_max_mw,
        dt_hours=dt_hours,
        bess=bess,
        record_series=include_timeseries,
    )

    out: dict[str, Any] = {
        "feasible": res.feasible,
        "infeasibility_reason": res.infeasibility_reason,
        "steps": n_steps,
        "dt_hours": dt_hours,
        "summary": {
            "baseline_energy_cost_eur": res.baseline_energy_cost_eur,
            "bess_grid_energy_cost_eur": res.bess_grid_energy_cost_eur,
            "degradation_cost_eur": res.degradation_cost_eur,
            "total_cost_eur": res.total_cost_eur,
            "bess_dispatch_only_cost_eur": (
                res.total_cost_eur - res.baseline_energy_cost_eur
                if res.feasible
                else math.nan
            ),
            "net_arbitrage_savings_eur": res.net_arbitrage_savings_eur,
            "peak_grid_mw_before": res.peak_grid_mw_before,
            "peak_grid_mw_after": res.peak_grid_mw_after,
            "peak_shaved_mw": res.peak_shaved_mw,
            "total_charge_mwh": res.total_charge_mwh,
            "total_discharge_mwh": res.total_discharge_mwh,
            "equivalent_full_cycles": (
                (0.5 * (res.total_charge_mwh + res.total_discharge_mwh))
                / bess.energy_capacity_mwh
                if bess.energy_capacity_mwh > 0.0 and res.feasible
                else 0.0
            ),
        },
    }
    if include_timeseries and res.feasible:
        out["timeseries"] = {
            "charge_mw": res.charge_mw,
            "discharge_mw": res.discharge_mw,
            "net_grid_mw": res.net_grid_mw,
            "soc_mwh": res.soc_mwh,
            "shadow_price_eur_per_mwh": res.shadow_prices_eur_per_mwh,
        }
    return out


# ---------------------------------------------------------------------------
# 4. Multi-Year Load Growth Projection & NPV Upgrade Deferral Engine
# ---------------------------------------------------------------------------


def _net_mva_from_pq(
    net_mw: Sequence[float],
    reactive_mvar: Sequence[float],
    const_pf: float | None,
    *,
    bess_unity_pf: bool,
) -> tuple[float, ...]:
    """Compute post-BESS apparent power S_net(t) (MVA)."""
    if not bess_unity_pf and const_pf is not None:
        return tuple(abs(p) / const_pf for p in net_mw)
    return tuple(math.hypot(p, q) for p, q in zip(net_mw, reactive_mvar, strict=True))


def _compact_bess_result(
    res: _BessDispatchCoreResult,
    record_series: bool,
) -> _BessDispatchCoreResult:
    """Strip time-series lists from a dispatch result unless record_series is True."""
    if record_series:
        return res
    return _BessDispatchCoreResult(
        feasible=res.feasible,
        infeasibility_reason=res.infeasibility_reason,
        charge_mw=[],
        discharge_mw=[],
        net_grid_mw=[],
        soc_mwh=[],
        shadow_prices_eur_per_mwh=[],
        baseline_energy_cost_eur=res.baseline_energy_cost_eur,
        bess_grid_energy_cost_eur=res.bess_grid_energy_cost_eur,
        degradation_cost_eur=res.degradation_cost_eur,
        total_cost_eur=res.total_cost_eur,
        net_arbitrage_savings_eur=res.net_arbitrage_savings_eur,
        peak_grid_mw_before=res.peak_grid_mw_before,
        peak_grid_mw_after=res.peak_grid_mw_after,
        peak_shaved_mw=res.peak_shaved_mw,
        total_charge_mwh=res.total_charge_mwh,
        total_discharge_mwh=res.total_discharge_mwh,
    )


def _eval_bess_at_mva_ceiling(
    ceil_mva: float,
    load_mw: Sequence[float],
    reactive_mvar: Sequence[float],
    const_pf: float | None,
    prices: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    bess: _BessSpec,
    compliance_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    limits: Mapping[str, float],
    *,
    is_emergency: bool,
    bess_unity_pf: bool,
) -> tuple[_BessDispatchCoreResult, tuple[float, ...], bool]:
    """Solve BESS dispatch at ceil_mva and verify post-BESS IEC 60076-7 compliance."""
    p_ceil = _active_power_ceiling_from_mva(
        ceil_mva, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
    )
    net_min = tuple(-c for c in p_ceil)
    res = _solve_bess_slope_trick_core(
        load_mw=load_mw,
        price_eur_per_mwh=prices,
        net_min_mw=net_min,
        net_max_mw=p_ceil,
        dt_hours=dt_hours,
        bess=bess,
        record_series=True,
    )
    if not res.feasible:
        return res, (), False
    net_mva = _net_mva_from_pq(
        res.net_grid_mw, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
    )
    ok = _all_contingencies_compliant(
        compliance_sets,
        net_mva,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    )
    return res, net_mva, ok


def _find_iec_verified_bess_dispatch(
    load_mw: Sequence[float],
    reactive_mvar: Sequence[float],
    const_pf: float | None,
    prices: Sequence[float],
    ambient_temps: Sequence[float],
    dt_hours: float,
    bess: _BessSpec,
    compliance_sets: Sequence[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]],
    limits: Mapping[str, float],
    initial_mva_ceiling: float,
    *,
    is_emergency: bool,
    bess_unity_pf: bool,
    record_series: bool,
) -> tuple[_BessDispatchCoreResult, tuple[float, ...], float, bool]:
    """Dispatch BESS under MVA ceiling and verify actual post-BESS IEC 60076-7 compliance.

    If pre-peak BESS charging or arbitrage elevates top-oil/hot-spot temperature above
    IEC thermal limits under ``initial_mva_ceiling``, brackets down to the continuous
    thermal MVA rating (and below if transient overshoot occurs) and bisects to find
    the highest IEC-compliant ceiling.

    Returns (dispatch_result, post_bess_mva, applied_mva_ceiling, iec_verified_compliant).
    """
    res0, mva0, ok0 = _eval_bess_at_mva_ceiling(
        initial_mva_ceiling,
        load_mw,
        reactive_mvar,
        const_pf,
        prices,
        ambient_temps,
        dt_hours,
        bess,
        compliance_sets,
        limits,
        is_emergency=is_emergency,
        bess_unity_pf=bess_unity_pf,
    )
    if not res0.feasible:
        return _compact_bess_result(res0, record_series), (), initial_mva_ceiling, False
    if ok0:
        return (
            _compact_bess_result(res0, record_series),
            mva0,
            initial_mva_ceiling,
            True,
        )

    c_cont = _bisect_continuous_mva_rating(
        compliance_sets,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    )

    hi_noncomp = initial_mva_ceiling
    last_res = res0
    last_mva = mva0
    lo_infeas: float | None = None
    best_ok: tuple[_BessDispatchCoreResult, tuple[float, ...], float] | None = None

    # 1. Bracket downward starting at the continuous thermal rating when below hi_noncomp.
    if 0.0 < c_cont < hi_noncomp:
        res_c, mva_c, ok_c = _eval_bess_at_mva_ceiling(
            c_cont,
            load_mw,
            reactive_mvar,
            const_pf,
            prices,
            ambient_temps,
            dt_hours,
            bess,
            compliance_sets,
            limits,
            is_emergency=is_emergency,
            bess_unity_pf=bess_unity_pf,
        )
        if res_c.feasible and ok_c:
            best_ok = (res_c, mva_c, c_cont)
        elif res_c.feasible:
            hi_noncomp = c_cont
            last_res = res_c
            last_mva = mva_c
        else:
            lo_infeas = c_cont

    # 2. If still not bracketed and still LP-feasible, step geometrically below hi_noncomp.
    if best_ok is None and lo_infeas is None:
        c_try = hi_noncomp * 0.95
        for _ in range(18):
            if c_try <= 1e-6:
                c_try = 0.0
            res_t, mva_t, ok_t = _eval_bess_at_mva_ceiling(
                c_try,
                load_mw,
                reactive_mvar,
                const_pf,
                prices,
                ambient_temps,
                dt_hours,
                bess,
                compliance_sets,
                limits,
                is_emergency=is_emergency,
                bess_unity_pf=bess_unity_pf,
            )
            if res_t.feasible and ok_t:
                best_ok = (res_t, mva_t, c_try)
                break
            if res_t.feasible:
                hi_noncomp = c_try
                last_res = res_t
                last_mva = mva_t
            else:
                lo_infeas = c_try
                break
            if c_try == 0.0:
                break
            c_try *= 0.85

    # 3. If bounded below by LP infeasibility, bisect [lo_infeas, hi_noncomp] toward min feasible ceiling.
    if best_ok is None and lo_infeas is not None:
        lo_f = lo_infeas
        for _ in range(16):
            if hi_noncomp - lo_f <= 1e-4 * max(1.0, hi_noncomp):
                break
            mid = 0.5 * (lo_f + hi_noncomp)
            res_m, mva_m, ok_m = _eval_bess_at_mva_ceiling(
                mid,
                load_mw,
                reactive_mvar,
                const_pf,
                prices,
                ambient_temps,
                dt_hours,
                bess,
                compliance_sets,
                limits,
                is_emergency=is_emergency,
                bess_unity_pf=bess_unity_pf,
            )
            if not res_m.feasible:
                lo_f = mid
            elif ok_m:
                best_ok = (res_m, mva_m, mid)
                break
            else:
                hi_noncomp = mid
                last_res = res_m
                last_mva = mva_m

    # 4. Once a compliant ceiling is bracketed, bisect upward to maximize compliant headroom.
    if best_ok is not None:
        lo_ok = best_ok[2]
        for _ in range(14):
            if hi_noncomp - lo_ok <= 1e-4 * max(1.0, hi_noncomp):
                break
            mid = 0.5 * (lo_ok + hi_noncomp)
            res_m, mva_m, ok_m = _eval_bess_at_mva_ceiling(
                mid,
                load_mw,
                reactive_mvar,
                const_pf,
                prices,
                ambient_temps,
                dt_hours,
                bess,
                compliance_sets,
                limits,
                is_emergency=is_emergency,
                bess_unity_pf=bess_unity_pf,
            )
            if res_m.feasible and ok_m:
                lo_ok = mid
                best_ok = (res_m, mva_m, mid)
            else:
                hi_noncomp = mid
        return (
            _compact_bess_result(best_ok[0], record_series),
            best_ok[1],
            best_ok[2],
            True,
        )

    # 5. Fallback for spiky compliant baselines where a small BESS cannot shave spikes
    # down to c_cont: allow arbitrage up to c_cont without exceeding baseline load.
    p_cont = _active_power_ceiling_from_mva(
        c_cont, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
    )
    nw_min = tuple(min(-c, p) for c, p in zip(p_cont, load_mw, strict=True))
    nw_max = tuple(max(c, p) for c, p in zip(p_cont, load_mw, strict=True))
    res_nw = _solve_bess_slope_trick_core(
        load_mw=load_mw,
        price_eur_per_mwh=prices,
        net_min_mw=nw_min,
        net_max_mw=nw_max,
        dt_hours=dt_hours,
        bess=bess,
        record_series=True,
    )
    if res_nw.feasible:
        nw_mva = _net_mva_from_pq(
            res_nw.net_grid_mw, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
        )
        if _all_contingencies_compliant(
            compliance_sets,
            nw_mva,
            ambient_temps,
            dt_hours,
            limits,
            is_emergency=is_emergency,
        ):
            return _compact_bess_result(res_nw, record_series), nw_mva, c_cont, True

    base_mva = _net_mva_from_pq(
        load_mw, reactive_mvar, const_pf, bess_unity_pf=bess_unity_pf
    )
    if _all_contingencies_compliant(
        compliance_sets,
        base_mva,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    ):
        idle_res = _solve_bess_slope_trick_core(
            load_mw=load_mw,
            price_eur_per_mwh=prices,
            net_min_mw=load_mw,
            net_max_mw=load_mw,
            dt_hours=dt_hours,
            bess=bess,
            record_series=True,
        )
        if idle_res.feasible:
            return (
                _compact_bess_result(idle_res, record_series),
                base_mva,
                max(base_mva),
                True,
            )

    return _compact_bess_result(last_res, record_series), last_mva, hi_noncomp, False


def _clamped_avoided_lol_fraction(
    base_unit_summaries: Sequence[tuple[_TransformerSpec, _ThermalRunSummary]],
    post_unit_summaries: Sequence[tuple[_TransformerSpec, _ThermalRunSummary]],
    cum_base_frac: list[float],
    cum_bess_frac: list[float],
    annualization_factor: float,
) -> float:
    """MVA-weighted incremental avoided insulation life fraction, clamped to [0, 1] per unit."""
    total_mva = math.fsum(u.rated_mva for u, _ in base_unit_summaries)
    if total_mva <= 0.0:
        return 0.0
    avoided_terms: list[float] = []
    for idx, ((u, base_s), (_, post_s)) in enumerate(
        zip(base_unit_summaries, post_unit_summaries, strict=True)
    ):
        raw_base = max(
            0.0, (base_s.lol_hours * annualization_factor) / u.insulation_life_hours
        )
        raw_bess = max(
            0.0, (post_s.lol_hours * annualization_factor) / u.insulation_life_hours
        )
        prev_base = cum_base_frac[idx]
        next_base = min(1.0, prev_base + raw_base)
        cum_base_frac[idx] = next_base

        prev_bess = cum_bess_frac[idx]
        next_bess = min(1.0, prev_bess + raw_bess)
        cum_bess_frac[idx] = next_bess

        avoided_terms.append(
            u.rated_mva * ((next_base - prev_base) - (next_bess - prev_bess))
        )
    return math.fsum(avoided_terms) / total_mva


def analyze_substation_upgrade_deferral(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Run end-to-end IEC 60076-7 thermal load sharing, N-1 contingency, BESS peak shaving,
    multi-year load growth projection, and discounted NPV upgrade deferral analysis.

    Args:
        payload: Mapping containing:
            - ``transformers``: sequence of substation transformer specs
            - ``load_mw``: sequence of year-0 substation active load (MW)
            - optional ``reactive_mvar`` (MVAr) or ``power_factor`` (default 0.95)
            - ``ambient_temp_c``: scalar or sequence (deg C; default 20.0)
            - ``price_eur_per_mwh``: scalar or sequence of electricity tariff (EUR/MWh)
            - ``dt_hours``: step duration in hours (default 1.0)
            - ``bess``: BESS technical parameters mapping
            - ``economics``: economic/growth parameters mapping:
                - ``load_growth_cagr`` (float >= 0; default 0.04)
                - ``planning_horizon_years`` (int >= 1; default 15)
                - ``discount_rate`` (float >= 0; default 0.06)
                - ``upgrade_capex_eur`` (float >= 0; required)
                - ``bess_capex_eur_per_mwh`` (float >= 0; default 250000.0)
                - ``bess_capex_eur_per_mw`` (float >= 0; default 150000.0)
                - ``bess_fixed_capex_eur`` (float >= 0; default 0.0)
                - ``bess_opex_eur_per_mw_year`` (float >= 0; default 10000.0)
                - ``bess_opex_pct_capex`` (float >= 0; default 0.0)
                - ``bess_lifetime_years`` (int >= 1; defaults to planning_horizon_years)
                - ``transformer_replacement_cost_eur`` (float >= 0; defaults to upgrade_capex_eur)
            - optional ``sharing_mode`` (``"impedance"`` default), ``compliance_mode``
              (``"n_minus_1"`` default if N>=2 else ``"n_minus_0"``), ``thermal_limits``,
              ``bess_unity_pf`` (bool, default True), ``include_timeseries`` (bool, default False).

    Returns:
        Comprehensive JSON-serializable dictionary with parallel load sharing,
        N-0/N-1 IEC 60076-7 thermal results, year-0 BESS dispatch, multi-year growth
        & deferral schedule, NPV economics, and strict baseline/with_bess/delta comparison.
    """
    data = _require_mapping(payload, "payload")
    units = _parse_transformers(data.get("transformers"))
    load_mw, reactive_mvar, load_mva, const_pf = _resolve_load_pq_s(data)
    n_steps = len(load_mw)
    dt_hours = _require_float(
        data.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    ambient_temps = _broadcast_float_sequence(
        data.get("ambient_temp_c", 20.0),
        "ambient_temp_c",
        n_steps,
        min_value=-100.0,
        max_value=150.0,
        strict_min=True,
        strict_max=True,
    )
    prices = _broadcast_float_sequence(
        data.get("price_eur_per_mwh", 0.0), "price_eur_per_mwh", n_steps
    )
    bess = _parse_bess_spec(_require_mapping(data.get("bess"), "bess"))
    econ = _require_mapping(data.get("economics"), "economics")
    limits = _parse_limits(data.get("thermal_limits"))
    bess_unity_pf = _require_bool(data.get("bess_unity_pf", True), "bess_unity_pf")
    include_timeseries = _require_bool(
        data.get("include_timeseries", False), "include_timeseries"
    )

    raw_sharing = data.get("sharing_mode", "impedance")
    if raw_sharing not in ("impedance", "optimal_thermal", "optimal_loss"):
        raise ValueError(
            f"sharing_mode must be 'impedance', 'optimal_thermal', or 'optimal_loss', got {raw_sharing!r}"
        )
    sharing_mode: SharingMode = raw_sharing

    default_comp: ComplianceMode = "n_minus_1" if len(units) >= 2 else "n_minus_0"
    raw_comp = data.get("compliance_mode", default_comp)
    if raw_comp not in ("n_minus_1", "n_minus_0"):
        raise ValueError(
            f"compliance_mode must be 'n_minus_1' or 'n_minus_0', got {raw_comp!r}"
        )
    if raw_comp == "n_minus_1" and len(units) < 2:
        raise ValueError("compliance_mode='n_minus_1' requires at least 2 transformers")
    compliance_mode: ComplianceMode = raw_comp

    # Parse economics & load growth parameters
    cagr = _require_float(
        econ.get("load_growth_cagr", econ.get("cagr", 0.04)),
        "economics.load_growth_cagr",
        min_value=0.0,
        max_value=1.0,
    )
    horizon_years = _require_int(
        econ.get("planning_horizon_years", 15),
        "economics.planning_horizon_years",
        min_value=1,
        max_value=100,
    )
    discount_rate = _require_float(
        econ.get("discount_rate", 0.06),
        "economics.discount_rate",
        min_value=0.0,
        max_value=1.0,
    )
    upgrade_capex = _require_float(
        econ.get("upgrade_capex_eur"),
        "economics.upgrade_capex_eur",
        min_value=0.0,
    )
    bess_capex_mwh = _require_float(
        econ.get("bess_capex_eur_per_mwh", 250_000.0),
        "economics.bess_capex_eur_per_mwh",
        min_value=0.0,
    )
    bess_capex_mw = _require_float(
        econ.get("bess_capex_eur_per_mw", 150_000.0),
        "economics.bess_capex_eur_per_mw",
        min_value=0.0,
    )
    bess_fixed_capex = _require_float(
        econ.get("bess_fixed_capex_eur", 0.0),
        "economics.bess_fixed_capex_eur",
        min_value=0.0,
    )
    bess_opex_mw_yr = _require_float(
        econ.get("bess_opex_eur_per_mw_year", 10_000.0),
        "economics.bess_opex_eur_per_mw_year",
        min_value=0.0,
    )
    bess_opex_pct = _require_float(
        econ.get("bess_opex_pct_capex", 0.0),
        "economics.bess_opex_pct_capex",
        min_value=0.0,
        max_value=1.0,
    )
    bess_lifetime_years = _require_int(
        econ.get("bess_lifetime_years", horizon_years),
        "economics.bess_lifetime_years",
        min_value=1,
        max_value=100,
    )
    tx_replacement_cost = _require_float(
        econ.get("transformer_replacement_cost_eur", upgrade_capex),
        "economics.transformer_replacement_cost_eur",
        min_value=0.0,
    )

    total_hours = n_steps * dt_hours
    annualization_factor = _HOURS_PER_YEAR / total_hours

    # 1. Year-0 load sharing & N-0/N-1 contingency baseline
    load_sharing = compute_parallel_load_sharing(
        {
            "transformers": data["transformers"],
            "substation_load_mva": load_mva,
            "dt_hours": dt_hours,
            "include_timeseries": False,
        }
    )
    contingency_y0 = analyze_n_minus_1_contingency(
        {
            "transformers": data["transformers"],
            "load_mw": load_mw,
            "reactive_mvar": reactive_mvar if const_pf is None else None,
            "power_factor": const_pf if const_pf is not None else 0.95,
            "ambient_temp_c": ambient_temps,
            "dt_hours": dt_hours,
            "sharing_mode": sharing_mode,
            "thermal_limits": data.get("thermal_limits"),
            "bess_unity_pf": bess_unity_pf,
        }
    )

    # Active transformer sets governing compliance
    n0_weights = _select_weights(units, sharing_mode)
    n0_sets: list[tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]] = [
        (units, n0_weights)
    ]
    if compliance_mode == "n_minus_1":
        compliance_sets: list[
            tuple[tuple[_TransformerSpec, ...], tuple[float, ...]]
        ] = [
            (
                tuple(u for i, u in enumerate(units) if i != out_idx),
                _select_weights(
                    tuple(u for i, u in enumerate(units) if i != out_idx), sharing_mode
                ),
            )
            for out_idx in range(len(units))
        ]
        is_emergency = True
    else:
        compliance_sets = n0_sets
        is_emergency = False

    # Analytical baseline breach year via uniform scaling headroom
    alpha_y0 = _bisect_scaling_headroom(
        compliance_sets,
        load_mva,
        ambient_temps,
        dt_hours,
        limits,
        is_emergency=is_emergency,
    )
    if cagr > 0.0 and math.isfinite(alpha_y0):
        exact_baseline_breach_year: float | None = (
            0.0 if alpha_y0 < 1.0 else math.log(alpha_y0) / math.log(1.0 + cagr)
        )
    elif alpha_y0 < 1.0:
        exact_baseline_breach_year = 0.0
    else:
        exact_baseline_breach_year = None

    # 2. Multi-year load-growth projection (years 0 .. horizon_years)
    baseline_upgrade_year: int | None = None
    bess_upgrade_year: int | None = None
    yearly_projection: list[dict[str, Any]] = []

    y0_bess_dispatch: _BessDispatchCoreResult | None = None
    y0_post_bess_n0_hs = math.nan
    y0_post_bess_n1_hs: float | None = None
    y0_post_bess_n0_lol = math.nan
    y0_post_bess_peak_mva = math.nan
    y0_base_n0_lol = math.fsum(
        float(u["loss_of_life_hours"]) for u in contingency_y0["n_minus_0"]["units"]
    )

    eval_years = min(horizon_years, bess_lifetime_years)
    pv_arb_terms: list[float] = []
    pv_lol_terms: list[float] = []
    cum_base_lol_frac: list[float] = [0.0] * len(units)
    cum_bess_lol_frac: list[float] = [0.0] * len(units)

    for year in range(horizon_years + 1):
        growth = (1.0 + cagr) ** year
        load_mw_y = tuple(p * growth for p in load_mw)
        q_y = tuple(q * growth for q in reactive_mvar)
        s_y = tuple(s * growth for s in load_mva)
        peak_mva_y = max(s_y)

        # Baseline N-0 and compliance evaluation for year y
        _, base_n0_hs, _, _, base_n0_units = _evaluate_fleet_thermal(
            units, n0_weights, s_y, ambient_temps, dt_hours, limits, is_emergency=False
        )
        base_compliant = True
        base_comp_hs = -math.inf
        for c_units, c_weights in compliance_sets:
            c_ok, c_hs, _, _, _ = _evaluate_fleet_thermal(
                c_units,
                c_weights,
                s_y,
                ambient_temps,
                dt_hours,
                limits,
                is_emergency=is_emergency,
            )
            if not c_ok:
                base_compliant = False
            if c_hs > base_comp_hs:
                base_comp_hs = c_hs

        if not base_compliant and baseline_upgrade_year is None:
            baseline_upgrade_year = year

        arb_annual_y = 0.0
        lol_value_annual_y = 0.0
        post_n0_hs_y: float | None = None
        post_comp_hs_y: float | None = None
        post_peak_mva_y: float | None = None
        applied_ceil_y: float | None = None

        if year >= bess_lifetime_years:
            # Retired BESS: no dispatch, no deferral, no arbitrage, no LoL credit
            bess_compliant_y = base_compliant
            post_mva_y = s_y
            post_peak_mva_y = peak_mva_y
            post_n0_hs_y = base_n0_hs
            post_comp_hs_y = base_comp_hs
            if not bess_compliant_y and bess_upgrade_year is None:
                bess_upgrade_year = year
        else:
            # Determine exact clipped MVA ceiling for year y under compliance sets
            ceil_mva_y = _bisect_clipped_mva_ceiling(
                compliance_sets,
                s_y,
                ambient_temps,
                dt_hours,
                limits,
                is_emergency=is_emergency,
            )

            bess_y = _degrade_bess_for_year(bess, year)
            dispatch_y, post_mva_y, applied_ceil_y, bess_compliant_y = (
                _find_iec_verified_bess_dispatch(
                    load_mw=load_mw_y,
                    reactive_mvar=q_y,
                    const_pf=const_pf,
                    prices=prices,
                    ambient_temps=ambient_temps,
                    dt_hours=dt_hours,
                    bess=bess_y,
                    compliance_sets=compliance_sets,
                    limits=limits,
                    initial_mva_ceiling=ceil_mva_y,
                    is_emergency=is_emergency,
                    bess_unity_pf=bess_unity_pf,
                    record_series=(year == 0 and include_timeseries),
                )
            )

            if not bess_compliant_y and bess_upgrade_year is None:
                bess_upgrade_year = year

            both_pre_upgrade = (
                baseline_upgrade_year is None or year < baseline_upgrade_year
            ) and (bess_upgrade_year is None or year < bess_upgrade_year)

            if bess_compliant_y and dispatch_y.feasible and post_mva_y:
                post_peak_mva_y = max(post_mva_y)
                _, post_n0_hs, _, _, post_n0_units = _evaluate_fleet_thermal(
                    units,
                    n0_weights,
                    post_mva_y,
                    ambient_temps,
                    dt_hours,
                    limits,
                    is_emergency=False,
                )
                post_n0_hs_y = post_n0_hs
                post_comp_hs = -math.inf
                for c_units, c_weights in compliance_sets:
                    _, c_hs, _, _, _ = _evaluate_fleet_thermal(
                        c_units,
                        c_weights,
                        post_mva_y,
                        ambient_temps,
                        dt_hours,
                        limits,
                        is_emergency=is_emergency,
                    )
                    if c_hs > post_comp_hs:
                        post_comp_hs = c_hs
                post_comp_hs_y = post_comp_hs

                arb_annual_y = (
                    dispatch_y.net_arbitrage_savings_eur * annualization_factor
                )
                if both_pre_upgrade:
                    avoided_lol_frac = _clamped_avoided_lol_fraction(
                        base_n0_units,
                        post_n0_units,
                        cum_base_lol_frac,
                        cum_bess_lol_frac,
                        annualization_factor,
                    )
                    lol_value_annual_y = tx_replacement_cost * avoided_lol_frac

                if year == 0:
                    y0_bess_dispatch = dispatch_y
                    y0_post_bess_n0_hs = post_n0_hs
                    y0_post_bess_n1_hs = (
                        post_comp_hs if compliance_mode == "n_minus_1" else None
                    )
                    y0_post_bess_n0_lol = math.fsum(
                        s.lol_hours for _, s in post_n0_units
                    )
                    y0_post_bess_peak_mva = post_peak_mva_y
            elif year < eval_years:
                # Post-upgrade arbitrage value on unconstrained substation (upgrade already built)
                unconstrained_bound = (
                    max(abs(p) for p in load_mw_y)
                    + max(bess_y.max_charge_mw, bess_y.max_discharge_mw)
                    + 1e6
                )
                arb_res = _solve_bess_slope_trick_core(
                    load_mw=load_mw_y,
                    price_eur_per_mwh=prices,
                    net_min_mw=(-unconstrained_bound,) * n_steps,
                    net_max_mw=(unconstrained_bound,) * n_steps,
                    dt_hours=dt_hours,
                    bess=bess_y,
                    record_series=(year == 0),
                )
                if arb_res.feasible:
                    arb_annual_y = (
                        arb_res.net_arbitrage_savings_eur * annualization_factor
                    )
                if year == 0:
                    if arb_res.feasible:
                        arb_net_mva = _net_mva_from_pq(
                            arb_res.net_grid_mw,
                            q_y,
                            const_pf,
                            bess_unity_pf=bess_unity_pf,
                        )
                        y0_post_bess_peak_mva = max(arb_net_mva)
                        post_peak_mva_y = y0_post_bess_peak_mva
                        y0_bess_dispatch = _compact_bess_result(
                            arb_res, include_timeseries
                        )
                    else:
                        y0_bess_dispatch = arb_res

            if year < eval_years:
                df = (1.0 + discount_rate) ** (-(year + 1))
                pv_arb_terms.append(arb_annual_y * df)
                if both_pre_upgrade:
                    pv_lol_terms.append(lol_value_annual_y * df)

        yearly_projection.append(
            {
                "year": year,
                "load_growth_factor": growth,
                "peak_load_mva_baseline": peak_mva_y,
                "peak_load_mva_with_bess": post_peak_mva_y,
                "baseline_compliant": base_compliant,
                "bess_compliant": bess_compliant_y,
                "baseline_n0_peak_hot_spot_c": base_n0_hs,
                "baseline_compliance_peak_hot_spot_c": base_comp_hs,
                "with_bess_n0_peak_hot_spot_c": post_n0_hs_y,
                "with_bess_compliance_peak_hot_spot_c": post_comp_hs_y,
                "applied_mva_ceiling": applied_ceil_y,
                "annualized_arbitrage_savings_eur": arb_annual_y,
                "annualized_lol_extension_value_eur": lol_value_annual_y,
            }
        )

    # 3. Exact years deferred & Discounted NPV Upgrade Deferral Valuation
    deferred_beyond_horizon = False
    if baseline_upgrade_year is None:
        years_deferred = 0
    elif bess_upgrade_year is None:
        years_deferred = horizon_years - baseline_upgrade_year
        deferred_beyond_horizon = True
    else:
        years_deferred = max(0, bess_upgrade_year - baseline_upgrade_year)

    # Standard textbook deferral formula: CAPEX_upgrade * (1 - (1 + r)^(-years_deferred))
    formula_deferral_eur = upgrade_capex * (
        1.0 - (1.0 + discount_rate) ** (-years_deferred)
    )
    # Present value discounted to t = 0 from baseline_upgrade_year
    if baseline_upgrade_year is not None and years_deferred > 0:
        pv_deferral_eur = formula_deferral_eur * (
            (1.0 + discount_rate) ** (-baseline_upgrade_year)
        )
    else:
        pv_deferral_eur = 0.0

    bess_rated_mw = max(bess.max_charge_mw, bess.max_discharge_mw)
    bess_capex_eur = (
        bess_fixed_capex
        + bess.energy_capacity_mwh * bess_capex_mwh
        + bess_rated_mw * bess_capex_mw
    )
    annual_opex_eur = bess_rated_mw * bess_opex_mw_yr + bess_capex_eur * bess_opex_pct
    pv_opex_eur = math.fsum(
        annual_opex_eur * ((1.0 + discount_rate) ** (-(y + 1)))
        for y in range(eval_years)
    )
    pv_arbitrage_eur = math.fsum(pv_arb_terms)
    pv_lol_extension_eur = math.fsum(pv_lol_terms)

    total_pv_benefits_eur = pv_deferral_eur + pv_arbitrage_eur + pv_lol_extension_eur
    total_pv_costs_eur = bess_capex_eur + pv_opex_eur
    net_npv_eur = total_pv_benefits_eur - total_pv_costs_eur
    bcr: float | None = (
        (total_pv_benefits_eur / total_pv_costs_eur)
        if total_pv_costs_eur > 0.0
        else None
    )

    # Baseline vs With-BESS total discounted substation cost comparison
    baseline_pv_upgrade_eur = (
        upgrade_capex * ((1.0 + discount_rate) ** (-baseline_upgrade_year))
        if baseline_upgrade_year is not None
        else 0.0
    )
    baseline_total_pv_cost_eur = baseline_pv_upgrade_eur
    with_bess_total_pv_cost_eur = baseline_total_pv_cost_eur - net_npv_eur

    y0_base_energy_cost = math.fsum(
        p * pi * dt_hours for p, pi in zip(load_mw, prices, strict=True)
    )
    y0_bess_total_cost = (
        y0_bess_dispatch.total_cost_eur
        if y0_bess_dispatch is not None and y0_bess_dispatch.feasible
        else y0_base_energy_cost
    )
    y0_peak_mw_before = max(abs(p) for p in load_mw)
    y0_peak_mw_after = (
        y0_bess_dispatch.peak_grid_mw_after
        if y0_bess_dispatch is not None and y0_bess_dispatch.feasible
        else y0_peak_mw_before
    )
    y0_peak_mva_before = max(load_mva)
    y0_peak_mva_after = (
        y0_post_bess_peak_mva
        if math.isfinite(y0_post_bess_peak_mva)
        else y0_peak_mva_before
    )

    y0_base_n0_hs = float(contingency_y0["n_minus_0"]["peak_hot_spot_c"])
    y0_base_n1_hs: float | None = contingency_y0["n_minus_1"]["peak_hot_spot_c"]
    y0_final_n0_hs = (
        y0_post_bess_n0_hs if math.isfinite(y0_post_bess_n0_hs) else y0_base_n0_hs
    )
    y0_final_n0_lol = (
        y0_post_bess_n0_lol if math.isfinite(y0_post_bess_n0_lol) else y0_base_n0_lol
    )

    baseline_block: dict[str, Any] = {
        "upgrade_year": baseline_upgrade_year,
        "exact_thermal_breach_year": exact_baseline_breach_year,
        "year_0_peak_mw": y0_peak_mw_before,
        "year_0_peak_mva": y0_peak_mva_before,
        "year_0_n0_peak_hot_spot_c": y0_base_n0_hs,
        "year_0_n1_peak_hot_spot_c": y0_base_n1_hs,
        "year_0_total_n0_lol_hours": y0_base_n0_lol,
        "year_0_energy_cost_eur": y0_base_energy_cost,
        "total_discounted_cost_eur": baseline_total_pv_cost_eur,
    }
    with_bess_block: dict[str, Any] = {
        "upgrade_year": bess_upgrade_year,
        "deferred_beyond_horizon": deferred_beyond_horizon,
        "year_0_peak_mw": y0_peak_mw_after,
        "year_0_peak_mva": y0_peak_mva_after,
        "year_0_n0_peak_hot_spot_c": y0_final_n0_hs,
        "year_0_n1_peak_hot_spot_c": y0_post_bess_n1_hs,
        "year_0_total_n0_lol_hours": y0_final_n0_lol,
        "year_0_energy_and_degradation_cost_eur": y0_bess_total_cost,
        "total_discounted_cost_eur": with_bess_total_pv_cost_eur,
    }
    delta_block: dict[str, Any] = {
        "years_deferred": years_deferred,
        "year_0_peak_mw_reduction": y0_peak_mw_before - y0_peak_mw_after,
        "year_0_peak_mva_reduction": y0_peak_mva_before - y0_peak_mva_after,
        "year_0_n0_peak_hot_spot_reduction_c": y0_base_n0_hs - y0_final_n0_hs,
        "year_0_n1_peak_hot_spot_reduction_c": (
            (y0_base_n1_hs - y0_post_bess_n1_hs)
            if (y0_base_n1_hs is not None and y0_post_bess_n1_hs is not None)
            else None
        ),
        "year_0_n0_lol_hours_saved": y0_base_n0_lol - y0_final_n0_lol,
        "year_0_energy_cost_savings_eur": y0_base_energy_cost - y0_bess_total_cost,
        "net_discounted_savings_npv_eur": baseline_total_pv_cost_eur
        - with_bess_total_pv_cost_eur,
    }

    result: dict[str, Any] = {
        "configuration": {
            "transformer_count": len(units),
            "sharing_mode": sharing_mode,
            "compliance_mode": compliance_mode,
            "steps": n_steps,
            "dt_hours": dt_hours,
            "load_growth_cagr": cagr,
            "planning_horizon_years": horizon_years,
            "discount_rate": discount_rate,
            "bess_lifetime_years": bess_lifetime_years,
        },
        "load_sharing": load_sharing,
        "contingency_year_0": contingency_y0,
        "deferral": {
            "baseline_upgrade_year": baseline_upgrade_year,
            "bess_upgrade_year": bess_upgrade_year,
            "exact_baseline_breach_year": exact_baseline_breach_year,
            "years_deferred": years_deferred,
            "deferred_beyond_horizon": deferred_beyond_horizon,
        },
        "npv_economics": {
            "upgrade_capex_eur": upgrade_capex,
            "formula_deferral_value_eur": formula_deferral_eur,
            "pv_upgrade_deferral_eur": pv_deferral_eur,
            "pv_arbitrage_savings_eur": pv_arbitrage_eur,
            "pv_lol_extension_eur": pv_lol_extension_eur,
            "total_pv_benefits_eur": total_pv_benefits_eur,
            "bess_capex_eur": bess_capex_eur,
            "annual_bess_opex_eur": annual_opex_eur,
            "pv_bess_opex_eur": pv_opex_eur,
            "total_pv_costs_eur": total_pv_costs_eur,
            "net_npv_eur": net_npv_eur,
            "benefit_cost_ratio": bcr,
            "economically_viable": net_npv_eur > 0.0,
        },
        "baseline": baseline_block,
        "with_bess": with_bess_block,
        "delta": delta_block,
        "yearly_projection": yearly_projection,
    }

    if (
        include_timeseries
        and y0_bess_dispatch is not None
        and y0_bess_dispatch.feasible
    ):
        result["year_0_bess_timeseries"] = {
            "charge_mw": y0_bess_dispatch.charge_mw,
            "discharge_mw": y0_bess_dispatch.discharge_mw,
            "net_grid_mw": y0_bess_dispatch.net_grid_mw,
            "soc_mwh": y0_bess_dispatch.soc_mwh,
            "shadow_price_eur_per_mwh": y0_bess_dispatch.shadow_prices_eur_per_mwh,
        }

    return result
