"""ISO 6976 Power-to-Gas Hydrogen Blending, Sabatier Methanation & Linepack Engine.

Pure standard-library calculation module modeling:
1. ISO 6976:2016 ideal and real-gas mixture properties (molar mass, compression
   factor Z, density, relative density, HHV, LHV, superior and inferior Wobbe
   Index) for CH4 / H2 / CO2 / N2 / C2H6 / C3H8 gas mixtures under statutory EU
   gas-grid presets (H-gas / EASEE-gas EN 16726, L-gas / Dutch G-gas, or custom).
2. Exact bisection solver for the maximum admissible direct H2 blend ratio
   subject to both real-gas Wobbe Index bounds and statutory H2 volumetric caps.
3. Stoichiometric Sabatier methanation (CO2 + 4 H2 -> CH4 + 2 H2O) coupled to
   water electrolysis with exact mass conservation, exothermic enthalpy release,
   and district-heating waste-heat recovery.
4. Multi-timestep Power-to-Gas dispatch with Wobbe-constrained direct H2
   blending, Sabatier overflow methanation, and gas-grid pipeline linepack
   storage arbitrage (pressure-inventory dynamics, compression energy, terminal
   inventory enforcement).

All public functions are pure, side-effect free, dict-in / dict-out, and use
``math.fsum`` exclusively for floating-point accumulation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Fundamental ISO 6976:2016 physical constants & component tables
# ---------------------------------------------------------------------------
GAS_COMPONENTS: tuple[str, ...] = ("CH4", "H2", "CO2", "N2", "C2H6", "C3H8")

_R_GAS_J_PER_MOL_K: float = 8.3144621  # ISO 6976:2016 molar gas constant
_P_STD_KPA: float = 101.325  # Standard reference pressure [kPa]
_P_STD_BAR: float = 1.01325  # Standard reference pressure [bar]
_M_AIR_G_PER_MOL: float = 28.96546  # Dry air molar mass [g/mol], ISO 6976:2016 Table 1
_M_H2O_G_PER_MOL: float = 18.01528  # Water molar mass [g/mol], ISO 6976:2016 Table 1

_SIMPLEX_TOL: float = 1e-6
_BISECT_ITERS: int = 64
_WOBBE_GRID_SAMPLES: int = 64
_EPS: float = 1e-12
_MAX_STATUTORY_H2_VOL_FRACTION: float = 0.20


@dataclass(frozen=True, slots=True)
class _ComponentData:
    """Pure-component ISO 6976:2016 property record."""

    molar_mass_g_mol: float
    hhv_mol_25_kj: float  # Ideal molar gross CV at 25 °C [kJ/mol]
    lhv_mol_25_kj: float  # Ideal molar net CV at 25 °C [kJ/mol]
    hhv_mol_15_kj: float  # Ideal molar gross CV at 15 °C [kJ/mol]
    lhv_mol_15_kj: float  # Ideal molar net CV at 15 °C [kJ/mol]
    summation_0c: float  # Summation factor s_j = sqrt(1 - Z_j) at 0 °C, 101.325 kPa
    summation_15c: float  # Summation factor s_j = sqrt(1 - Z_j) at 15 °C, 101.325 kPa


# ISO 6976:2016 Tables 1, 2, and 3 pure-component reference data.
# Note: For H2, Z > 1 at standard conditions; ISO 6976:2016 specifies s_j = 0.0
# in the quadratic summation-factor equation Z_mix = 1 - (sum x_i s_i)^2.
_COMPONENTS: dict[str, _ComponentData] = {
    "CH4": _ComponentData(
        molar_mass_g_mol=16.04246,
        hhv_mol_25_kj=890.58,
        lhv_mol_25_kj=802.55,
        hhv_mol_15_kj=891.51,
        lhv_mol_15_kj=802.62,
        summation_0c=0.0489,
        summation_15c=0.0445,
    ),
    "H2": _ComponentData(
        molar_mass_g_mol=2.01588,
        hhv_mol_25_kj=285.83,
        lhv_mol_25_kj=241.82,
        hhv_mol_15_kj=286.15,
        lhv_mol_15_kj=241.71,
        summation_0c=0.0,
        summation_15c=0.0,
    ),
    "CO2": _ComponentData(
        molar_mass_g_mol=44.0095,
        hhv_mol_25_kj=0.0,
        lhv_mol_25_kj=0.0,
        hhv_mol_15_kj=0.0,
        lhv_mol_15_kj=0.0,
        summation_0c=0.0821,
        summation_15c=0.0752,
    ),
    "N2": _ComponentData(
        molar_mass_g_mol=28.0134,
        hhv_mol_25_kj=0.0,
        lhv_mol_25_kj=0.0,
        hhv_mol_15_kj=0.0,
        lhv_mol_15_kj=0.0,
        summation_0c=0.0214,
        summation_15c=0.0170,
    ),
    "C2H6": _ComponentData(
        molar_mass_g_mol=30.06904,
        hhv_mol_25_kj=1560.69,
        lhv_mol_25_kj=1428.64,
        hhv_mol_15_kj=1562.14,
        lhv_mol_15_kj=1428.81,
        summation_0c=0.0997,
        summation_15c=0.0919,
    ),
    "C3H8": _ComponentData(
        molar_mass_g_mol=44.09562,
        hhv_mol_25_kj=2219.17,
        lhv_mol_25_kj=2043.11,
        hhv_mol_15_kj=2221.10,
        lhv_mol_15_kj=2043.33,
        summation_0c=0.1465,
        summation_15c=0.1344,
    ),
}


@dataclass(frozen=True, slots=True)
class _RefCondition:
    """ISO 6976 combustion / metering reference condition."""

    key: str
    t_comb_c: float
    t_meter_k: float
    v0_l_per_mol: float  # Ideal molar volume R * T_m / p_0 [L/mol == m^3/kmol]
    z_air: float  # Dry air compression factor at metering T, 101.325 kPa


_REF_CONDITIONS: dict[str, _RefCondition] = {
    "25_0": _RefCondition(
        key="25_0",
        t_comb_c=25.0,
        t_meter_k=273.15,
        v0_l_per_mol=(_R_GAS_J_PER_MOL_K * 273.15) / _P_STD_KPA,
        z_air=0.99941,
    ),
    "15_15": _RefCondition(
        key="15_15",
        t_comb_c=15.0,
        t_meter_k=288.15,
        v0_l_per_mol=(_R_GAS_J_PER_MOL_K * 288.15) / _P_STD_KPA,
        z_air=0.99959,
    ),
}

# Statutory EU gas-grid Wobbe Index bands [MJ/Nm^3] at 25/0 °C and [MJ/Sm^3] at 15/15 °C.
# H-gas: EASEE-gas CBP 2005-001/02 & EN 16726 (46.44..54.00 MJ/Nm^3 at 25/0 °C).
# L-gas: Dutch G-gas / Regeling Gaskwaliteit (43.46..44.41 MJ/Nm^3 at 25/0 °C).
_GRID_SPEC_WOBBE: dict[tuple[str, str], tuple[float, float]] = {
    ("H_gas", "25_0"): (46.44, 54.00),
    ("L_gas", "25_0"): (43.46, 44.41),
    ("H_gas", "15_15"): (44.02, 51.19),
    ("L_gas", "15_15"): (41.20, 42.10),
}

_DEFAULT_BASE_COMPOSITIONS: dict[str, dict[str, float]] = {
    "H_gas": {
        "CH4": 0.90,
        "H2": 0.0,
        "CO2": 0.01,
        "N2": 0.03,
        "C2H6": 0.05,
        "C3H8": 0.01,
    },
    "L_gas": {
        "CH4": 0.813,
        "H2": 0.0,
        "CO2": 0.009,
        "N2": 0.143,
        "C2H6": 0.029,
        "C3H8": 0.006,
    },
}

# Sabatier methanation thermodynamic constants at 25 °C (298.15 K):
#   CO2(g) + 4 H2(g) -> CH4(g) + 2 H2O(g)
# Exact first-law enthalpy consistency with ISO 6976:2016 Table 3 molar LHVs:
#   4 * 241.82 - 802.55 = 164.73 kJ/mol CH4 (literature: ~165 kJ/mol).
_LHV_MOL_H2_25_KJ: float = _COMPONENTS["H2"].lhv_mol_25_kj
_LHV_MOL_CH4_25_KJ: float = _COMPONENTS["CH4"].lhv_mol_25_kj
_HHV_MOL_CH4_25_KJ: float = _COMPONENTS["CH4"].hhv_mol_25_kj
_SABATIER_EXOTHERMIC_KJ_PER_MOL: float = 4.0 * _LHV_MOL_H2_25_KJ - _LHV_MOL_CH4_25_KJ
_ETA_SABATIER_THERMO_MAX: float = _LHV_MOL_CH4_25_KJ / (4.0 * _LHV_MOL_H2_25_KJ)
_N_CH4_MOL_PER_KWH_LHV: float = 3600.0 / _LHV_MOL_CH4_25_KJ
_CO2_TONNES_PER_KWH_CH4_LHV: float = (
    _N_CH4_MOL_PER_KWH_LHV * _COMPONENTS["CO2"].molar_mass_g_mol / 1_000_000.0
)
_EXOTHERMIC_KWH_PER_KWH_CH4_LHV: float = (
    _SABATIER_EXOTHERMIC_KJ_PER_MOL / _LHV_MOL_CH4_25_KJ
)

# Default operational parameters
_DEFAULT_ETA_ELEC_LHV: float = 0.68
_DEFAULT_SABATIER_CONVERSION: float = 1.0
_DEFAULT_ETA_HEAT_RECOVERY: float = 0.80
_DEFAULT_CO2_PRICE_EUR_PER_T: float = 50.0
_DEFAULT_HEAT_CREDIT_EUR_PER_KWH: float = 0.04
_DEFAULT_P_MIN_BAR: float = 20.0
_DEFAULT_P_MAX_BAR: float = 40.0
_DEFAULT_PIPE_TEMP_C: float = 10.0
_DEFAULT_PIPE_Z: float = 0.95
_DEFAULT_COMPRESSION_KWH_PER_KWH_TH: float = 0.01


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(obj: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(obj, Mapping):
        raise ValueError(f"'{name}' must be a mapping, got {type(obj).__name__}")
    return obj


def _require_float(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(
            f"'{name}' must be a finite real number (not bool), got {type(val).__name__}"
        )
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"'{name}' must be finite, got {val!r}")
    return fval


def _require_bool(val: Any, name: str) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"'{name}' must be a bool, got {type(val).__name__}")
    return val


def _require_float_in_range(
    val: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    min_inclusive: bool = True,
    max_inclusive: bool = True,
) -> float:
    fval = _require_float(val, name)
    if min_val is not None:
        if min_inclusive and fval < min_val:
            raise ValueError(f"'{name}' must be >= {min_val}, got {fval}")
        if not min_inclusive and fval <= min_val:
            raise ValueError(f"'{name}' must be > {min_val}, got {fval}")
    if max_val is not None:
        if max_inclusive and fval > max_val:
            raise ValueError(f"'{name}' must be <= {max_val}, got {fval}")
        if not max_inclusive and fval >= max_val:
            raise ValueError(f"'{name}' must be < {max_val}, got {fval}")
    return fval


def _require_sequence_floats(
    val: Any,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    if isinstance(val, (str, bytes, Mapping)) or not isinstance(val, Sequence):
        raise ValueError(f"'{name}' must be a sequence of finite floats")
    if len(val) == 0:
        raise ValueError(f"'{name}' must be non-empty")
    out: list[float] = []
    for idx, item in enumerate(val):
        fitem = _require_float(item, f"{name}[{idx}]")
        if non_negative and fitem < 0.0:
            raise ValueError(f"'{name}[{idx}]' must be >= 0.0, got {fitem}")
        out.append(fitem)
    return out


def _validate_reference_condition(val: Any) -> _RefCondition:
    if not isinstance(val, str) or val not in _REF_CONDITIONS:
        allowed = ", ".join(sorted(_REF_CONDITIONS))
        raise ValueError(
            f"'reference_condition' must be one of ({allowed}), got {val!r}"
        )
    return _REF_CONDITIONS[val]


def _validate_grid_spec_and_bounds(
    params: Mapping[str, Any],
    ref: _RefCondition,
) -> tuple[str, float, float, float]:
    grid_spec = params.get("grid_spec", "H_gas")
    if not isinstance(grid_spec, str) or grid_spec not in ("H_gas", "L_gas", "custom"):
        raise ValueError(
            f"'grid_spec' must be 'H_gas', 'L_gas', or 'custom', got {grid_spec!r}"
        )

    raw_w_min = params.get("wobbe_min_mj_nm3")
    raw_w_max = params.get("wobbe_max_mj_nm3")

    if grid_spec == "custom":
        if raw_w_min is None or raw_w_max is None:
            raise ValueError(
                "'wobbe_min_mj_nm3' and 'wobbe_max_mj_nm3' are required when grid_spec='custom'"
            )
        w_min = _require_float_in_range(
            raw_w_min, "wobbe_min_mj_nm3", min_val=0.0, min_inclusive=False
        )
        w_max = _require_float_in_range(
            raw_w_max, "wobbe_max_mj_nm3", min_val=0.0, min_inclusive=False
        )
    else:
        preset_min, preset_max = _GRID_SPEC_WOBBE[(grid_spec, ref.key)]
        w_min = (
            preset_min
            if raw_w_min is None
            else _require_float_in_range(
                raw_w_min, "wobbe_min_mj_nm3", min_val=0.0, min_inclusive=False
            )
        )
        w_max = (
            preset_max
            if raw_w_max is None
            else _require_float_in_range(
                raw_w_max, "wobbe_max_mj_nm3", min_val=0.0, min_inclusive=False
            )
        )

    if w_min >= w_max:
        raise ValueError(
            f"'wobbe_min_mj_nm3' ({w_min}) must be strictly less than "
            f"'wobbe_max_mj_nm3' ({w_max})"
        )

    h2_max = _require_float_in_range(
        params.get("h2_max_vol_fraction", _MAX_STATUTORY_H2_VOL_FRACTION),
        "h2_max_vol_fraction",
        min_val=0.0,
        max_val=_MAX_STATUTORY_H2_VOL_FRACTION,
    )
    return grid_spec, w_min, w_max, h2_max


def _validate_composition(raw: Any, name: str = "composition") -> dict[str, float]:
    mapping = _require_mapping(raw, name)
    if len(mapping) == 0:
        raise ValueError(f"'{name}' must not be empty")

    parsed: dict[str, float] = {comp: 0.0 for comp in GAS_COMPONENTS}
    for key, val in mapping.items():
        if not isinstance(key, str) or key not in _COMPONENTS:
            allowed = ", ".join(GAS_COMPONENTS)
            raise ValueError(
                f"Unknown gas component {key!r} in '{name}'; allowed: ({allowed})"
            )
        frac = _require_float_in_range(
            val, f"{name}[{key!r}]", min_val=0.0, max_val=1.0
        )
        parsed[key] = frac

    total = math.fsum(parsed.values())
    if abs(total - 1.0) > _SIMPLEX_TOL:
        raise ValueError(
            f"'{name}' mole fractions must sum to 1.0 within {_SIMPLEX_TOL}, got {total:.9f}"
        )
    if total != 1.0:
        parsed = {comp: val / total for comp, val in parsed.items()}
    return parsed


# ---------------------------------------------------------------------------
# Fast internal ISO 6976 mixture kernel
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Iso6976Eval:
    molar_mass_g_mol: float
    z_mix: float
    ideal_density_kg_nm3: float
    real_density_kg_nm3: float
    d_ideal: float
    d_real: float
    hhv_ideal_mj_nm3: float
    lhv_ideal_mj_nm3: float
    hhv_real_mj_nm3: float
    lhv_real_mj_nm3: float
    wobbe_s_ideal_mj_nm3: float
    wobbe_i_ideal_mj_nm3: float
    wobbe_s_real_mj_nm3: float
    wobbe_i_real_mj_nm3: float
    lhv_mol_kj: float


def _eval_iso6976_core(
    comp: Mapping[str, float],
    ref: _RefCondition,
) -> _Iso6976Eval:
    """Compute ISO 6976:2016 ideal and real-gas properties for a validated simplex."""
    is_25 = ref.key == "25_0"
    m_terms: list[float] = []
    hhv_terms: list[float] = []
    lhv_terms: list[float] = []
    s_terms: list[float] = []

    for name in GAS_COMPONENTS:
        x_i = comp[name]
        if x_i == 0.0:
            continue
        c = _COMPONENTS[name]
        m_terms.append(x_i * c.molar_mass_g_mol)
        hhv_terms.append(x_i * (c.hhv_mol_25_kj if is_25 else c.hhv_mol_15_kj))
        lhv_terms.append(x_i * (c.lhv_mol_25_kj if is_25 else c.lhv_mol_15_kj))
        s_terms.append(x_i * (c.summation_0c if is_25 else c.summation_15c))

    molar_mass = math.fsum(m_terms)
    hhv_mol = math.fsum(hhv_terms)
    lhv_mol = math.fsum(lhv_terms)
    s_mix = math.fsum(s_terms)

    z_mix = 1.0 - s_mix * s_mix
    d_ideal = molar_mass / _M_AIR_G_PER_MOL
    d_real = d_ideal * (ref.z_air / z_mix)

    ideal_density = molar_mass / ref.v0_l_per_mol
    real_density = ideal_density / z_mix

    hhv_ideal = hhv_mol / ref.v0_l_per_mol
    lhv_ideal = lhv_mol / ref.v0_l_per_mol
    hhv_real = hhv_ideal / z_mix
    lhv_real = lhv_ideal / z_mix

    sqrt_d_ideal = math.sqrt(d_ideal)
    sqrt_d_real = math.sqrt(d_real)

    return _Iso6976Eval(
        molar_mass_g_mol=molar_mass,
        z_mix=z_mix,
        ideal_density_kg_nm3=ideal_density,
        real_density_kg_nm3=real_density,
        d_ideal=d_ideal,
        d_real=d_real,
        hhv_ideal_mj_nm3=hhv_ideal,
        lhv_ideal_mj_nm3=lhv_ideal,
        hhv_real_mj_nm3=hhv_real,
        lhv_real_mj_nm3=lhv_real,
        wobbe_s_ideal_mj_nm3=hhv_ideal / sqrt_d_ideal,
        wobbe_i_ideal_mj_nm3=lhv_ideal / sqrt_d_ideal,
        wobbe_s_real_mj_nm3=hhv_real / sqrt_d_real,
        wobbe_i_real_mj_nm3=lhv_real / sqrt_d_real,
        lhv_mol_kj=lhv_mol,
    )


def _format_iso6976_result(
    comp: dict[str, float],
    ev: _Iso6976Eval,
    ref: _RefCondition,
    grid_spec: str,
    w_min: float,
    w_max: float,
    h2_max: float,
) -> dict[str, Any]:
    h2_frac = comp["H2"]
    wobbe_ok = (w_min - _EPS) <= ev.wobbe_s_real_mj_nm3 <= (w_max + _EPS)
    h2_ok = h2_frac <= (h2_max + _EPS)
    return {
        "reference_condition": ref.key,
        "grid_spec": grid_spec,
        "composition": dict(comp),
        "molar_mass_g_per_mol": ev.molar_mass_g_mol,
        "compressibility_z": ev.z_mix,
        "ideal_density_kg_nm3": ev.ideal_density_kg_nm3,
        "real_density_kg_nm3": ev.real_density_kg_nm3,
        "ideal_relative_density": ev.d_ideal,
        "relative_density": ev.d_real,
        "hhv_ideal_mj_nm3": ev.hhv_ideal_mj_nm3,
        "lhv_ideal_mj_nm3": ev.lhv_ideal_mj_nm3,
        "hhv_mj_nm3": ev.hhv_real_mj_nm3,
        "lhv_mj_nm3": ev.lhv_real_mj_nm3,
        "hhv_kwh_nm3": ev.hhv_real_mj_nm3 / 3.6,
        "lhv_kwh_nm3": ev.lhv_real_mj_nm3 / 3.6,
        "wobbe_superior_ideal_mj_nm3": ev.wobbe_s_ideal_mj_nm3,
        "wobbe_inferior_ideal_mj_nm3": ev.wobbe_i_ideal_mj_nm3,
        "wobbe_superior_mj_nm3": ev.wobbe_s_real_mj_nm3,
        "wobbe_inferior_mj_nm3": ev.wobbe_i_real_mj_nm3,
        "wobbe_superior_kwh_nm3": ev.wobbe_s_real_mj_nm3 / 3.6,
        "wobbe_inferior_kwh_nm3": ev.wobbe_i_real_mj_nm3 / 3.6,
        "h2_vol_fraction": h2_frac,
        "wobbe_min_mj_nm3": w_min,
        "wobbe_max_mj_nm3": w_max,
        "h2_max_vol_fraction": h2_max,
        "wobbe_compliant": wobbe_ok,
        "h2_vol_compliant": h2_ok,
        "is_compliant": wobbe_ok and h2_ok,
    }


def _blend_with_h2(base_comp: Mapping[str, float], f_inj: float) -> dict[str, float]:
    """Return molar composition after injecting mole fraction ``f_inj`` of pure H2."""
    keep = 1.0 - f_inj
    return {
        comp: (
            keep * base_comp[comp] + f_inj if comp == "H2" else keep * base_comp[comp]
        )
        for comp in GAS_COMPONENTS
    }


def _h2_energy_fraction_lhv(
    base_comp: Mapping[str, float],
    f_inj: float,
    ref: _RefCondition,
) -> float:
    """Exact LHV energy fraction contributed by injected H2 at mole fraction ``f_inj``."""
    if f_inj <= 0.0:
        return 0.0
    is_25 = ref.key == "25_0"
    lhv_h2 = (
        _COMPONENTS["H2"].lhv_mol_25_kj if is_25 else _COMPONENTS["H2"].lhv_mol_15_kj
    )
    lhv_base = math.fsum(
        base_comp[name]
        * (
            _COMPONENTS[name].lhv_mol_25_kj
            if is_25
            else _COMPONENTS[name].lhv_mol_15_kj
        )
        for name in GAS_COMPONENTS
    )
    h2_num = f_inj * lhv_h2
    denom = math.fsum((h2_num, (1.0 - f_inj) * lhv_base))
    return 0.0 if denom <= 0.0 else h2_num / denom


def _solve_max_h2_fraction_core(
    base_comp: dict[str, float],
    ref: _RefCondition,
    w_min: float,
    w_max: float,
    h2_max: float,
) -> tuple[bool, float, str]:
    """Find the largest ``f_inj`` in ``[0, f_cap]`` with Wobbe continuously in ``[w_min, w_max]``."""
    base_ev = _eval_iso6976_core(base_comp, ref)
    x_h2_base = base_comp["H2"]

    if x_h2_base > h2_max + _EPS:
        return False, 0.0, "base_h2_exceeds_cap"
    if (
        base_ev.wobbe_s_real_mj_nm3 < w_min - _EPS
        or base_ev.wobbe_s_real_mj_nm3 > w_max + _EPS
    ):
        return False, 0.0, "base_wobbe_out_of_spec"

    if x_h2_base >= 1.0 - _EPS or h2_max <= x_h2_base:
        return True, 0.0, "h2_vol_cap"

    f_cap = min(1.0, max(0.0, (h2_max - x_h2_base) / (1.0 - x_h2_base)))
    if f_cap <= 0.0:
        return True, 0.0, "h2_vol_cap"

    # Scan [0, f_cap] on a fine grid to locate the first Wobbe violation bracket
    # (ISO 6976 Wobbe(alpha) can be non-monotonic over large intervals).
    prev_f = 0.0
    violation_bracket: tuple[float, float, str] | None = None
    for idx in range(1, _WOBBE_GRID_SAMPLES + 1):
        cand_f = f_cap * (idx / _WOBBE_GRID_SAMPLES)
        cand_w = _eval_iso6976_core(
            _blend_with_h2(base_comp, cand_f), ref
        ).wobbe_s_real_mj_nm3
        if cand_w < w_min:
            violation_bracket = (prev_f, cand_f, "wobbe_min")
            break
        if cand_w > w_max:
            violation_bracket = (prev_f, cand_f, "wobbe_max")
            break
        prev_f = cand_f

    if violation_bracket is None:
        return True, f_cap, "h2_vol_cap"

    lo, hi, bound_kind = violation_bracket
    for _ in range(_BISECT_ITERS):
        mid = 0.5 * (lo + hi)
        mid_w = _eval_iso6976_core(
            _blend_with_h2(base_comp, mid), ref
        ).wobbe_s_real_mj_nm3
        if w_min <= mid_w <= w_max:
            lo = mid
        else:
            hi = mid

    # Guarantee strict compliance at the returned lower endpoint ``lo``.
    return True, lo, bound_kind


def _solve_n2_ballast_for_ch4(
    target_wobbe_mj_nm3: float,
    ref: _RefCondition,
) -> tuple[float, dict[str, float]]:
    """Find N2 mole fraction so ``(1-x)*CH4 + x*N2`` matches ``target_wobbe_mj_nm3``."""
    lo = 0.0
    hi = 1.0
    for _ in range(_BISECT_ITERS):
        mid = 0.5 * (lo + hi)
        comp = {
            "CH4": 1.0 - mid,
            "H2": 0.0,
            "CO2": 0.0,
            "N2": mid,
            "C2H6": 0.0,
            "C3H8": 0.0,
        }
        w_mid = _eval_iso6976_core(comp, ref).wobbe_s_real_mj_nm3
        if w_mid > target_wobbe_mj_nm3:
            lo = mid
        else:
            hi = mid
    x_n2 = 0.5 * (lo + hi)
    return x_n2, {
        "CH4": 1.0 - x_n2,
        "H2": 0.0,
        "CO2": 0.0,
        "N2": x_n2,
        "C2H6": 0.0,
        "C3H8": 0.0,
    }


# ---------------------------------------------------------------------------
# Public API 1: ISO 6976 gas mixture properties & Wobbe Index
# ---------------------------------------------------------------------------
def compute_iso6976_gas_properties(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute ISO 6976:2016 ideal and real-gas properties and Wobbe Index.

    Args:
        params: Input dictionary with keys:
            - ``composition`` (Mapping[str, float]): Mole fractions of
              ``CH4``, ``H2``, ``CO2``, ``N2``, ``C2H6``, ``C3H8`` summing to 1.0.
            - ``reference_condition`` (str, optional): ``"25_0"`` (25 °C / 0 °C,
              default) or ``"15_15"`` (15 °C / 15 °C).
            - ``grid_spec`` (str, optional): ``"H_gas"`` (default), ``"L_gas"``,
              or ``"custom"``.
            - ``wobbe_min_mj_nm3`` / ``wobbe_max_mj_nm3`` (float, optional):
              Wobbe Index compliance band [MJ/Nm³] (or [MJ/Sm³] at 15/15 °C).
            - ``h2_max_vol_fraction`` (float, optional): Max H2 mole/volume
              fraction in ``[0.0, 0.20]`` (default ``0.20``).

    Returns:
        Dictionary of ISO 6976 molar mass, compression factor Z, ideal/real
        density, relative density, HHV, LHV, superior/inferior Wobbe Index,
        and statutory compliance flags.
    """
    p = _require_mapping(params, "params")
    if "composition" not in p:
        raise ValueError("'composition' is required")
    comp = _validate_composition(p["composition"], "composition")
    ref = _validate_reference_condition(p.get("reference_condition", "25_0"))
    grid_spec, w_min, w_max, h2_max = _validate_grid_spec_and_bounds(p, ref)
    ev = _eval_iso6976_core(comp, ref)
    return _format_iso6976_result(comp, ev, ref, grid_spec, w_min, w_max, h2_max)


# ---------------------------------------------------------------------------
# Public API 2: Maximum admissible direct H2 blend ratio solver
# ---------------------------------------------------------------------------
def solve_max_h2_blend_fraction(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve the exact maximum admissible direct H2 blend ratio via bisection.

    Finds the highest injected H2 mole/volume fraction into ``base_composition``
    such that every blend from 0% up to that ceiling complies with both the
    ISO 6976 real-gas superior Wobbe Index band ``[wobbe_min, wobbe_max]`` and
    the volumetric H2 ceiling ``h2_max_vol_fraction``.

    Args:
        params: Input dictionary with keys:
            - ``base_composition`` (Mapping[str, float]): Base gas mole fractions.
            - ``reference_condition`` (str, optional): ``"25_0"`` or ``"15_15"``.
            - ``grid_spec`` (str, optional): ``"H_gas"``, ``"L_gas"``, or ``"custom"``.
            - ``wobbe_min_mj_nm3`` / ``wobbe_max_mj_nm3`` (float, optional):
              Superior Wobbe Index bounds [MJ/Nm³].
            - ``h2_max_vol_fraction`` (float, optional): Max H2 fraction in
              ``[0.0, 0.20]`` (default ``0.20``).

    Returns:
        Dictionary with ``base_gas_compliant``, ``max_h2_injection_fraction``,
        ``max_h2_total_vol_fraction``, ``max_h2_energy_fraction_lhv``,
        ``binding_constraint``, ``base_properties``, ``blended_properties``,
        and ``wobbe_margin_mj_nm3``.
    """
    p = _require_mapping(params, "params")
    if "base_composition" not in p:
        raise ValueError("'base_composition' is required")
    base_comp = _validate_composition(p["base_composition"], "base_composition")
    ref = _validate_reference_condition(p.get("reference_condition", "25_0"))
    grid_spec, w_min, w_max, h2_max = _validate_grid_spec_and_bounds(p, ref)

    base_ok, f_inj_max, binding = _solve_max_h2_fraction_core(
        base_comp, ref, w_min, w_max, h2_max
    )
    blended_comp = _blend_with_h2(base_comp, f_inj_max)
    base_ev = _eval_iso6976_core(base_comp, ref)
    blended_ev = _eval_iso6976_core(blended_comp, ref)
    wobbe_margin = min(
        blended_ev.wobbe_s_real_mj_nm3 - w_min,
        w_max - blended_ev.wobbe_s_real_mj_nm3,
    )

    return {
        "base_gas_compliant": base_ok,
        "max_h2_injection_fraction": f_inj_max,
        "max_h2_total_vol_fraction": blended_comp["H2"],
        "max_h2_energy_fraction_lhv": _h2_energy_fraction_lhv(
            base_comp, f_inj_max, ref
        ),
        "binding_constraint": binding,
        "base_properties": _format_iso6976_result(
            base_comp, base_ev, ref, grid_spec, w_min, w_max, h2_max
        ),
        "blended_properties": _format_iso6976_result(
            blended_comp, blended_ev, ref, grid_spec, w_min, w_max, h2_max
        ),
        "wobbe_margin_mj_nm3": wobbe_margin,
    }


# ---------------------------------------------------------------------------
# Public API 3: Stoichiometric Sabatier methanation & electrolyser coupling
# ---------------------------------------------------------------------------
def evaluate_sabatier_conversion(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate stoichiometric Sabatier methanation and electrolyser coupling.

    Reaction: ``CO2 + 4 H2 -> CH4 + 2 H2O`` (exothermic ``164.73 kJ/mol CH4``
    at 25 °C, exact first-law consistency with ISO 6976:2016 molar LHVs).

    Args:
        params: Input dictionary with keys:
            - ``h2_input_kwh_lhv`` (float): H2 LHV energy entering the Sabatier
              reactor [kWh_th], OR ``electrolyser_input_kwh`` (float): electrical
              input to electrolyser [kWh_el] (mutually exclusive).
            - ``eta_elec_lhv`` (float, optional): Electrolyser LHV efficiency in
              ``(0, 1]`` (default ``0.68``).
            - ``conversion_efficiency`` (float, optional): Stoichiometric H2
              chemical conversion fraction in ``(0, 1]`` (default ``1.0``).
            - ``eta_heat_recovery`` (float, optional): Recoverable fraction of
              exothermic Sabatier heat in ``[0, 1]`` (default ``0.80``).
            - ``reference_condition`` (str, optional): ``"25_0"`` or ``"15_15"``.

    Returns:
        Dictionary of stoichiometric molar, mass [kg], volumetric [Nm³], and
        energy [kWh] balances, efficiencies, and exact conservation residuals.
    """
    p = _require_mapping(params, "params")
    has_h2 = "h2_input_kwh_lhv" in p and p["h2_input_kwh_lhv"] is not None
    has_elec = "electrolyser_input_kwh" in p and p["electrolyser_input_kwh"] is not None
    if has_h2 == has_elec:
        raise ValueError(
            "Provide exactly one of 'h2_input_kwh_lhv' or 'electrolyser_input_kwh'"
        )

    eta_elec = _require_float_in_range(
        p.get("eta_elec_lhv", _DEFAULT_ETA_ELEC_LHV),
        "eta_elec_lhv",
        min_val=0.0,
        max_val=1.0,
        min_inclusive=False,
    )
    conv_eff = _require_float_in_range(
        p.get("conversion_efficiency", _DEFAULT_SABATIER_CONVERSION),
        "conversion_efficiency",
        min_val=0.0,
        max_val=1.0,
        min_inclusive=False,
    )
    eta_heat = _require_float_in_range(
        p.get("eta_heat_recovery", _DEFAULT_ETA_HEAT_RECOVERY),
        "eta_heat_recovery",
        min_val=0.0,
        max_val=1.0,
    )
    ref = _validate_reference_condition(p.get("reference_condition", "25_0"))

    if has_h2:
        h2_in_kwh = _require_float_in_range(
            p["h2_input_kwh_lhv"], "h2_input_kwh_lhv", min_val=0.0
        )
        elec_in_kwh = h2_in_kwh / eta_elec
    else:
        elec_in_kwh = _require_float_in_range(
            p["electrolyser_input_kwh"], "electrolyser_input_kwh", min_val=0.0
        )
        h2_in_kwh = elec_in_kwh * eta_elec
    elec_loss_kwh = elec_in_kwh - h2_in_kwh

    n_h2_in = (h2_in_kwh * 3600.0) / _LHV_MOL_H2_25_KJ
    n_h2_reacted = n_h2_in * conv_eff
    n_h2_unconverted = n_h2_in - n_h2_reacted
    n_ch4 = 0.25 * n_h2_reacted
    n_co2 = n_ch4
    n_h2o = 2.0 * n_ch4

    h2_in_kg = (n_h2_in * _COMPONENTS["H2"].molar_mass_g_mol) / 1000.0
    h2_reacted_kg = (n_h2_reacted * _COMPONENTS["H2"].molar_mass_g_mol) / 1000.0
    h2_unconverted_kg = (n_h2_unconverted * _COMPONENTS["H2"].molar_mass_g_mol) / 1000.0
    co2_in_kg = (n_co2 * _COMPONENTS["CO2"].molar_mass_g_mol) / 1000.0
    ch4_out_kg = (n_ch4 * _COMPONENTS["CH4"].molar_mass_g_mol) / 1000.0
    h2o_out_kg = (n_h2o * _M_H2O_G_PER_MOL) / 1000.0

    is_25 = ref.key == "25_0"
    z_ch4 = (
        1.0
        - (
            _COMPONENTS["CH4"].summation_0c
            if is_25
            else _COMPONENTS["CH4"].summation_15c
        )
        ** 2
    )
    z_co2 = (
        1.0
        - (
            _COMPONENTS["CO2"].summation_0c
            if is_25
            else _COMPONENTS["CO2"].summation_15c
        )
        ** 2
    )
    v_mol_m3 = ref.v0_l_per_mol / 1000.0
    h2_in_nm3 = n_h2_in * v_mol_m3
    co2_in_nm3 = n_co2 * v_mol_m3 * z_co2
    ch4_out_nm3 = n_ch4 * v_mol_m3 * z_ch4

    ch4_out_kwh_lhv = (n_ch4 * _LHV_MOL_CH4_25_KJ) / 3600.0
    ch4_out_kwh_hhv = (n_ch4 * _HHV_MOL_CH4_25_KJ) / 3600.0
    h2_unconverted_kwh = (n_h2_unconverted * _LHV_MOL_H2_25_KJ) / 3600.0
    exo_heat_total_kwh = (n_ch4 * _SABATIER_EXOTHERMIC_KJ_PER_MOL) / 3600.0
    waste_heat_rec_kwh = exo_heat_total_kwh * eta_heat
    waste_heat_unrec_kwh = exo_heat_total_kwh - waste_heat_rec_kwh

    eta_sab_lhv = _ETA_SABATIER_THERMO_MAX * conv_eff
    eta_p2sng_lhv = eta_elec * eta_sab_lhv
    eta_overall_chp = (
        math.fsum((ch4_out_kwh_lhv, waste_heat_rec_kwh)) / elec_in_kwh
        if elec_in_kwh > 0.0
        else 0.0
    )

    mass_in_kg = math.fsum((h2_in_kg, co2_in_kg))
    mass_out_kg = math.fsum((ch4_out_kg, h2o_out_kg, h2_unconverted_kg))
    mass_err_kg = mass_in_kg - mass_out_kg

    sab_energy_err_kwh = h2_in_kwh - math.fsum(
        (ch4_out_kwh_lhv, waste_heat_rec_kwh, waste_heat_unrec_kwh, h2_unconverted_kwh)
    )
    sys_energy_err_kwh = elec_in_kwh - math.fsum(
        (
            elec_loss_kwh,
            ch4_out_kwh_lhv,
            waste_heat_rec_kwh,
            waste_heat_unrec_kwh,
            h2_unconverted_kwh,
        )
    )

    return {
        "reference_condition": ref.key,
        "electrolyser_input_kwh": elec_in_kwh,
        "electrolyser_loss_kwh": elec_loss_kwh,
        "h2_input_kwh_lhv": h2_in_kwh,
        "h2_in_mol": n_h2_in,
        "h2_in_kg": h2_in_kg,
        "h2_in_nm3": h2_in_nm3,
        "h2_reacted_kg": h2_reacted_kg,
        "h2_unconverted_kg": h2_unconverted_kg,
        "h2_unconverted_kwh_lhv": h2_unconverted_kwh,
        "co2_in_mol": n_co2,
        "co2_in_kg": co2_in_kg,
        "co2_in_nm3": co2_in_nm3,
        "ch4_out_mol": n_ch4,
        "ch4_out_kg": ch4_out_kg,
        "ch4_out_nm3": ch4_out_nm3,
        "ch4_out_kwh_lhv": ch4_out_kwh_lhv,
        "ch4_out_kwh_hhv": ch4_out_kwh_hhv,
        "h2o_out_mol": n_h2o,
        "h2o_out_kg": h2o_out_kg,
        "exothermic_heat_total_kwh": exo_heat_total_kwh,
        "waste_heat_recovered_kwh": waste_heat_rec_kwh,
        "waste_heat_unrecovered_kwh": waste_heat_unrec_kwh,
        "exothermic_enthalpy_kj_per_mol": _SABATIER_EXOTHERMIC_KJ_PER_MOL,
        "eta_elec_lhv": eta_elec,
        "eta_sabatier_thermo_max": _ETA_SABATIER_THERMO_MAX,
        "eta_sabatier_lhv": eta_sab_lhv,
        "eta_power_to_sng_lhv": eta_p2sng_lhv,
        "eta_overall_chp_lhv": eta_overall_chp,
        "mass_in_kg": mass_in_kg,
        "mass_out_kg": mass_out_kg,
        "mass_balance_error_kg": mass_err_kg,
        "sabatier_energy_balance_error_kwh": sab_energy_err_kwh,
        "system_energy_balance_error_kwh": sys_energy_err_kwh,
    }


# ---------------------------------------------------------------------------
# Pure-Python stdlib binary heap helpers (no extra imports beyond core 5)
# ---------------------------------------------------------------------------
def _heap_push(heap: list[tuple[float, int]], item: tuple[float, int]) -> None:
    heap.append(item)
    idx = len(heap) - 1
    while idx > 0:
        parent = (idx - 1) >> 1
        if heap[idx] < heap[parent]:
            heap[idx], heap[parent] = heap[parent], heap[idx]
            idx = parent
        else:
            break


def _heap_pop(heap: list[tuple[float, int]]) -> tuple[float, int]:
    top = heap[0]
    last = heap.pop()
    if heap:
        heap[0] = last
        n = len(heap)
        idx = 0
        while True:
            left = (idx << 1) + 1
            right = left + 1
            smallest = idx
            if left < n and heap[left] < heap[smallest]:
                smallest = left
            if right < n and heap[right] < heap[smallest]:
                smallest = right
            if smallest != idx:
                heap[idx], heap[smallest] = heap[smallest], heap[idx]
                idx = smallest
            else:
                break
    return top


@dataclass(slots=True)
class _SlopeSegment:
    """Active piecewise-linear derivative segment of Bellman value function V_t."""

    slope: float
    width: float


def _solve_linepack_bellman_dp(
    tank_capacity_kwh: float,
    x_init_kwh: float,
    step_flow_cap_kwh: float,
    enforce_terminal: bool,
    gas_prices: Sequence[float],
    elec_prices: Sequence[float],
    natgas_displaceable_kwh: list[float],
    res_rem_kwh: Sequence[float],
    elec_cap_rem_kwh: Sequence[float],
    sab_h2_rem_kwh: Sequence[float],
    eta_elec: float,
    eta_sab: float,
    co2_cost_per_kwh_ch4: float,
    heat_credit_per_kwh_ch4: float,
    comp_kwh_per_kwh_th: float,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Solve exact Stage-2 linepack arbitrage via O(T log T) 1D convex Bellman DP.

    Maintains the piecewise-linear derivative V_t'(x) on [0, C] with two lazy
    binary heaps (Slope Trick / infimal convolution), propagates exact dual
    shadow prices backward via boundary-slope clamping, and recovers an exact
    KKT-optimal primal trajectory via O(T) forward-backward interval propagation.

    Mutates ``natgas_displaceable_kwh`` in place by subtracting committed
    discharges. Returns ``(sng_res_to_lp, sng_grid_to_lp, natgas_to_lp, lp_discharge)``.
    """
    n = len(gas_prices)
    sng_res_to_lp = [0.0] * n
    sng_grid_to_lp = [0.0] * n
    natgas_to_lp = [0.0] * n
    lp_discharge = [0.0] * n

    if tank_capacity_kwh <= _EPS or step_flow_cap_kwh <= _EPS:
        return sng_res_to_lp, sng_grid_to_lp, natgas_to_lp, lp_discharge

    eta_p2sng = eta_elec * eta_sab

    # 1. Build per-step convex piecewise-linear stage cost f_t(u_t) on [-D_t, U_t]
    step_d: list[float] = [0.0] * n
    step_f_segs: list[list[tuple[float, float]]] = []
    step_ch_tranches: list[list[tuple[float, float, str]]] = []

    for t in range(n):
        g_price = gas_prices[t]
        e_price = elec_prices[t]
        comp_cost = comp_kwh_per_kwh_th * e_price

        d_t = min(natgas_displaceable_kwh[t], step_flow_cap_kwh)
        if d_t < _EPS:
            d_t = 0.0
        step_d[t] = d_t

        raw_tranches: list[tuple[float, float, str]] = []
        sng_cap_max = min(sab_h2_rem_kwh[t] * eta_sab, elec_cap_rem_kwh[t] * eta_p2sng)
        if sng_cap_max > _EPS and eta_p2sng > 0.0:
            if e_price >= 0.0:
                res_sng_cap = min(res_rem_kwh[t] * eta_p2sng, sng_cap_max)
                grid_sng_cap = max(0.0, sng_cap_max - res_sng_cap)
                if res_sng_cap > _EPS:
                    c_sng_res = math.fsum(
                        (co2_cost_per_kwh_ch4, -heat_credit_per_kwh_ch4, comp_cost)
                    )
                    raw_tranches.append((c_sng_res, res_sng_cap, "sng_res"))
                if grid_sng_cap > _EPS:
                    c_sng_grid = math.fsum(
                        (
                            e_price / eta_p2sng,
                            co2_cost_per_kwh_ch4,
                            -heat_credit_per_kwh_ch4,
                            comp_cost,
                        )
                    )
                    raw_tranches.append((c_sng_grid, grid_sng_cap, "sng_grid"))
            else:
                c_sng_grid = math.fsum(
                    (
                        e_price / eta_p2sng,
                        co2_cost_per_kwh_ch4,
                        -heat_credit_per_kwh_ch4,
                        comp_cost,
                    )
                )
                raw_tranches.append((c_sng_grid, sng_cap_max, "sng_grid"))

        c_natgas_ch = math.fsum((g_price, comp_cost))
        raw_tranches.append((c_natgas_ch, step_flow_cap_kwh, "natgas"))
        raw_tranches.sort(key=lambda item: item[0])

        # Truncate ascending charge tranches to step_flow_cap_kwh and ensure
        # convexity at u_t = 0 whenever d_t > 0 (prevents non-physical recycle)
        capped_tranches: list[tuple[float, float, str]] = []
        rem_cap = step_flow_cap_kwh
        for c_tr, w_tr, kind in raw_tranches:
            if rem_cap <= _EPS:
                break
            take = w_tr if w_tr < rem_cap else rem_cap
            if take > _EPS:
                c_dp = g_price if (d_t > 0.0 and c_tr < g_price) else c_tr
                capped_tranches.append((c_dp, take, kind))
                rem_cap -= take
        step_ch_tranches.append(capped_tranches)

        f_segs: list[tuple[float, float]] = []
        if d_t > 0.0:
            f_segs.append((g_price, d_t))
        for c_dp, w_tr, _ in capped_tranches:
            f_segs.append((c_dp, w_tr))
        step_f_segs.append(f_segs)

    # 2. Forward Bellman DP via two lazy binary heaps on [0, tank_capacity_kwh]
    min_heap: list[tuple[float, int]] = []
    max_heap: list[tuple[float, int]] = []
    segs: dict[int, _SlopeSegment] = {}
    next_pid = 0

    def _add_seg(slope: float, width: float) -> None:
        nonlocal next_pid
        if width <= _EPS:
            return
        pid = next_pid
        next_pid += 1
        segs[pid] = _SlopeSegment(slope=slope, width=width)
        _heap_push(min_heap, (slope, pid))
        _heap_push(max_heap, (-slope, pid))

    def _trim_left(need: float) -> float:
        last_slope = -math.inf
        rem = need
        while rem > _EPS and min_heap:
            _, pid = min_heap[0]
            seg = segs.get(pid)
            if seg is None or seg.width <= _EPS:
                _heap_pop(min_heap)
                continue
            last_slope = seg.slope
            if seg.width <= rem:
                rem -= seg.width
                del segs[pid]
                _heap_pop(min_heap)
            else:
                seg.width -= rem
                rem = 0.0
        return last_slope

    def _trim_right(need: float) -> float:
        last_slope = math.inf
        rem = need
        while rem > _EPS and max_heap:
            _, pid = max_heap[0]
            seg = segs.get(pid)
            if seg is None or seg.width <= _EPS:
                _heap_pop(max_heap)
                continue
            last_slope = seg.slope
            if seg.width <= rem:
                rem -= seg.width
                del segs[pid]
                _heap_pop(max_heap)
            else:
                seg.width -= rem
                rem = 0.0
        return last_slope

    dom_l = x_init_kwh
    dom_r = x_init_kwh
    p_low: list[float] = [-math.inf] * n
    p_high: list[float] = [math.inf] * n

    for t in range(n):
        d_t = step_d[t]
        f_segs = step_f_segs[t]
        u_max_t = math.fsum(w for _, w in f_segs) - d_t
        for slope, w in f_segs:
            _add_seg(slope, w)
        dom_l -= d_t
        dom_r += u_max_t
        if dom_l < -_EPS:
            p_low[t] = _trim_left(-dom_l)
            dom_l = 0.0
        elif dom_l < 0.0:
            dom_l = 0.0
        if dom_r > tank_capacity_kwh + _EPS:
            p_high[t] = _trim_right(dom_r - tank_capacity_kwh)
            dom_r = tank_capacity_kwh
        elif dom_r > tank_capacity_kwh:
            dom_r = tank_capacity_kwh

    # 3. Terminal shadow price & exact backward dual shadow-price clamping
    surviving = sorted(
        (seg.slope, seg.width) for seg in segs.values() if seg.width > _EPS
    )
    lam: list[float] = [0.0] * n
    if enforce_terminal:
        if not surviving:
            lam_term = 0.0
        elif x_init_kwh <= dom_l + _EPS:
            lam_term = surviving[0][0]
        else:
            pos = dom_l
            lam_term = surviving[-1][0]
            for slope, w in surviving:
                if pos + w >= x_init_kwh - _EPS:
                    lam_term = slope
                    break
                pos += w
        lam[n - 1] = min(p_high[n - 1], max(p_low[n - 1], lam_term))
    else:
        lam[n - 1] = min(p_high[n - 1], max(p_low[n - 1], 0.0))

    for t in range(n - 2, -1, -1):
        lam[t] = min(p_high[t], max(p_low[t], lam[t + 1]))

    # 4. Exact KKT step & state intervals + O(T) forward-backward primal recovery
    kkt_tol = 1e-11
    u_lo: list[float] = [0.0] * n
    u_hi: list[float] = [0.0] * n
    for t in range(n):
        d_t = step_d[t]
        f_segs = step_f_segs[t]
        lt = lam[t]
        w_strict = math.fsum(w for slope, w in f_segs if slope < lt - kkt_tol)
        w_le = math.fsum(w for slope, w in f_segs if slope <= lt + kkt_tol)
        u_lo[t] = -d_t + w_strict
        u_hi[t] = -d_t + w_le

    x_lo: list[float] = [0.0] * (n + 1)
    x_hi: list[float] = [tank_capacity_kwh] * (n + 1)
    x_lo[0] = x_init_kwh
    x_hi[0] = x_init_kwh
    for t in range(1, n):
        if lam[t - 1] < lam[t] - kkt_tol:
            x_lo[t] = tank_capacity_kwh
            x_hi[t] = tank_capacity_kwh
        elif lam[t - 1] > lam[t] + kkt_tol:
            x_lo[t] = 0.0
            x_hi[t] = 0.0
    if enforce_terminal:
        x_lo[n] = x_init_kwh
        x_hi[n] = x_init_kwh
    else:
        if lam[n - 1] > kkt_tol:
            x_lo[n] = 0.0
            x_hi[n] = 0.0
        elif lam[n - 1] < -kkt_tol:
            x_lo[n] = tank_capacity_kwh
            x_hi[n] = tank_capacity_kwh

    reach_lo: list[float] = [0.0] * (n + 1)
    reach_hi: list[float] = [tank_capacity_kwh] * (n + 1)
    reach_lo[0] = x_init_kwh
    reach_hi[0] = x_init_kwh
    for t in range(n):
        nxt_lo = max(x_lo[t + 1], reach_lo[t] + u_lo[t])
        nxt_hi = min(x_hi[t + 1], reach_hi[t] + u_hi[t])
        if nxt_lo > nxt_hi:
            mid = 0.5 * (nxt_lo + nxt_hi)
            mid = min(tank_capacity_kwh, max(0.0, mid))
            nxt_lo = mid
            nxt_hi = mid
        reach_lo[t + 1] = nxt_lo
        reach_hi[t + 1] = nxt_hi

    x_opt: list[float] = [0.0] * (n + 1)
    x_opt[n] = x_init_kwh if enforce_terminal else reach_lo[n]
    for t in range(n - 1, -1, -1):
        cand_lo = max(reach_lo[t], x_opt[t + 1] - u_hi[t])
        cand_hi = min(reach_hi[t], x_opt[t + 1] - u_lo[t])
        if cand_lo > cand_hi:
            picked = 0.5 * (cand_lo + cand_hi)
        else:
            picked = 0.5 * (cand_lo + cand_hi)
        x_opt[t] = min(tank_capacity_kwh, max(0.0, picked))
    x_opt[0] = x_init_kwh

    # 5. Decode net inventory delta u_t = x[t+1] - x[t] into physical flows
    for t in range(n):
        u_t = x_opt[t + 1] - x_opt[t]
        if u_t < -_EPS:
            dis = min(-u_t, step_d[t])
            lp_discharge[t] = dis
            natgas_displaceable_kwh[t] = max(0.0, natgas_displaceable_kwh[t] - dis)
        elif u_t > _EPS:
            rem = u_t
            for _, w_tr, kind in step_ch_tranches[t]:
                if rem <= _EPS:
                    break
                take = rem if rem < w_tr else w_tr
                if kind == "sng_res":
                    sng_res_to_lp[t] += take
                elif kind == "sng_grid":
                    sng_grid_to_lp[t] += take
                else:
                    natgas_to_lp[t] += take
                rem -= take

    return sng_res_to_lp, sng_grid_to_lp, natgas_to_lp, lp_discharge


# ---------------------------------------------------------------------------
# Public API 4: Multi-timestep Power-to-Gas dispatch & pipeline linepack engine
# ---------------------------------------------------------------------------
def calculate_power_to_gas_blending(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run multi-timestep Power-to-Gas H2 blending, Sabatier & linepack dispatch.

    Routes produced H2 first into direct gas-grid blending up to the exact
    binding ISO 6976 Wobbe / H2 volumetric ceiling, overflows excess H2 into
    Sabatier methanation with district waste-heat recovery whenever marginal
    SNG + heat value beats marginal electricity + CO2 cost, and dispatches
    pipeline linepack storage across timesteps to arbitrage low/negative
    electricity prices against natural-gas import costs.

    Args:
        params: Input dictionary (not mutated). Required keys:
            - ``elec_price_eur_per_kwh`` (Sequence[float]): Grid electricity
              prices [EUR/kWh_el] (may be negative).
            - ``gas_demand_kw_th`` (Sequence[float]) OR
              ``base_gas_flow_nm3_per_h`` (Sequence[float]): Gas load profile
              [kW_th LHV] or [Nm³/h] (mutually exclusive).
            - ``gas_price_eur_per_kwh_th`` (Sequence[float] | float): Natural
              gas import price [EUR/kWh_th LHV].
            Optional keys control ``curtailed_res_kw``, ``dt_hours``,
            ``base_composition``, ``grid_spec``, ``reference_condition``,
            ``wobbe_min_mj_nm3``, ``wobbe_max_mj_nm3``, ``h2_max_vol_fraction``,
            ``p_elec_max_kw``, ``eta_elec_lhv``, ``p_sabatier_h2_max_kw``,
            ``sabatier_conversion_efficiency``, ``eta_heat_recovery``,
            ``co2_price_eur_per_t``, ``heat_credit_eur_per_kwh_th``,
            ``pipe_geometric_volume_m3`` (or ``pipe_diameter_m`` +
            ``pipe_length_m``), ``p_min_bar``, ``p_max_bar``, ``p_init_bar``,
            ``pipe_temperature_c``, ``pipe_compressibility_z``,
            ``linepack_max_flow_kw_th``, ``compression_kwh_per_kwh_th``, and
            ``enforce_terminal_linepack``.

    Returns:
        Dictionary with ``metadata``, ``kpis``, and ``timeseries`` containing
        exact mass/energy/linepack balances, economics vs gas-only baseline,
        and per-timestep ISO 6976 Wobbe / H2 / pressure compliance.
    """
    p = _require_mapping(params, "params")

    # 1. Validate reference condition, grid spec, and base gas composition
    ref = _validate_reference_condition(p.get("reference_condition", "25_0"))
    grid_spec, w_min, w_max, h2_max = _validate_grid_spec_and_bounds(p, ref)

    raw_base_comp = p.get("base_composition")
    if raw_base_comp is None:
        if grid_spec == "custom":
            raise ValueError("'base_composition' is required when grid_spec='custom'")
        base_comp = dict(_DEFAULT_BASE_COMPOSITIONS[grid_spec])
    else:
        base_comp = _validate_composition(raw_base_comp, "base_composition")

    base_ok, f_inj_max_base, binding_blend = _solve_max_h2_fraction_core(
        base_comp, ref, w_min, w_max, h2_max
    )
    if not base_ok:
        raise ValueError(
            f"'base_composition' is not compliant with grid specification ({binding_blend})"
        )
    base_ev = _eval_iso6976_core(base_comp, ref)
    base_lhv_kwh_nm3 = base_ev.lhv_real_mj_nm3 / 3.6
    if base_lhv_kwh_nm3 <= 0.0:
        raise ValueError("'base_composition' must have strictly positive LHV")

    # 2. Validate time-series inputs and resolution
    if "elec_price_eur_per_kwh" not in p:
        raise ValueError("'elec_price_eur_per_kwh' is required")
    elec_prices = _require_sequence_floats(
        p["elec_price_eur_per_kwh"], "elec_price_eur_per_kwh"
    )
    n_steps = len(elec_prices)

    dt_hours = _require_float_in_range(
        p.get("dt_hours", 1.0), "dt_hours", min_val=0.0, min_inclusive=False
    )

    has_kw = "gas_demand_kw_th" in p and p["gas_demand_kw_th"] is not None
    has_nm3 = (
        "base_gas_flow_nm3_per_h" in p and p["base_gas_flow_nm3_per_h"] is not None
    )
    if has_kw == has_nm3:
        raise ValueError(
            "Provide exactly one of 'gas_demand_kw_th' or 'base_gas_flow_nm3_per_h'"
        )
    if has_kw:
        gas_demand_kw = _require_sequence_floats(
            p["gas_demand_kw_th"], "gas_demand_kw_th", non_negative=True
        )
        if len(gas_demand_kw) != n_steps:
            raise ValueError(
                f"'gas_demand_kw_th' length ({len(gas_demand_kw)}) must match "
                f"'elec_price_eur_per_kwh' length ({n_steps})"
            )
        gas_demand_kwh = [kw * dt_hours for kw in gas_demand_kw]
    else:
        base_flow_nm3_h = _require_sequence_floats(
            p["base_gas_flow_nm3_per_h"], "base_gas_flow_nm3_per_h", non_negative=True
        )
        if len(base_flow_nm3_h) != n_steps:
            raise ValueError(
                f"'base_gas_flow_nm3_per_h' length ({len(base_flow_nm3_h)}) must match "
                f"'elec_price_eur_per_kwh' length ({n_steps})"
            )
        gas_demand_kwh = [
            flow * base_lhv_kwh_nm3 * dt_hours for flow in base_flow_nm3_h
        ]

    if "gas_price_eur_per_kwh_th" not in p:
        raise ValueError("'gas_price_eur_per_kwh_th' is required")
    raw_gas_price = p["gas_price_eur_per_kwh_th"]
    if isinstance(raw_gas_price, (int, float)) and not isinstance(raw_gas_price, bool):
        scalar_gp = _require_float(raw_gas_price, "gas_price_eur_per_kwh_th")
        gas_prices = [scalar_gp] * n_steps
    else:
        gas_prices = _require_sequence_floats(raw_gas_price, "gas_price_eur_per_kwh_th")
        if len(gas_prices) != n_steps:
            raise ValueError(
                f"'gas_price_eur_per_kwh_th' length ({len(gas_prices)}) must match "
                f"'elec_price_eur_per_kwh' length ({n_steps})"
            )

    raw_res = p.get("curtailed_res_kw")
    if raw_res is None:
        curtailed_res_kwh = [0.0] * n_steps
    else:
        res_kw = _require_sequence_floats(
            raw_res, "curtailed_res_kw", non_negative=True
        )
        if len(res_kw) != n_steps:
            raise ValueError(
                f"'curtailed_res_kw' length ({len(res_kw)}) must match "
                f"'elec_price_eur_per_kwh' length ({n_steps})"
            )
        curtailed_res_kwh = [kw * dt_hours for kw in res_kw]

    # 3. Validate electrolyser, Sabatier, and economic parameters
    p_elec_max_kw = _require_float_in_range(
        p.get("p_elec_max_kw", 0.0), "p_elec_max_kw", min_val=0.0
    )
    eta_elec = _require_float_in_range(
        p.get("eta_elec_lhv", _DEFAULT_ETA_ELEC_LHV),
        "eta_elec_lhv",
        min_val=0.0,
        max_val=1.0,
        min_inclusive=False,
    )
    p_sabatier_h2_max_kw = _require_float_in_range(
        p.get("p_sabatier_h2_max_kw", 0.0), "p_sabatier_h2_max_kw", min_val=0.0
    )
    sab_conv_eff = _require_float_in_range(
        p.get("sabatier_conversion_efficiency", _DEFAULT_SABATIER_CONVERSION),
        "sabatier_conversion_efficiency",
        min_val=0.0,
        max_val=1.0,
        min_inclusive=False,
    )
    eta_heat_rec = _require_float_in_range(
        p.get("eta_heat_recovery", _DEFAULT_ETA_HEAT_RECOVERY),
        "eta_heat_recovery",
        min_val=0.0,
        max_val=1.0,
    )
    co2_price_eur_per_t = _require_float_in_range(
        p.get("co2_price_eur_per_t", _DEFAULT_CO2_PRICE_EUR_PER_T),
        "co2_price_eur_per_t",
        min_val=0.0,
    )
    heat_credit_eur_per_kwh = _require_float_in_range(
        p.get("heat_credit_eur_per_kwh_th", _DEFAULT_HEAT_CREDIT_EUR_PER_KWH),
        "heat_credit_eur_per_kwh_th",
        min_val=0.0,
    )

    # 4. Validate pipeline linepack geometry & pressure parameters
    has_vol = (
        "pipe_geometric_volume_m3" in p and p["pipe_geometric_volume_m3"] is not None
    )
    has_dim = ("pipe_diameter_m" in p and p["pipe_diameter_m"] is not None) or (
        "pipe_length_m" in p and p["pipe_length_m"] is not None
    )
    if has_vol and has_dim:
        raise ValueError(
            "Provide either 'pipe_geometric_volume_m3' or ('pipe_diameter_m' & 'pipe_length_m'), not both"
        )
    if has_vol:
        v_geom_m3 = _require_float_in_range(
            p["pipe_geometric_volume_m3"], "pipe_geometric_volume_m3", min_val=0.0
        )
    elif has_dim:
        if p.get("pipe_diameter_m") is None or p.get("pipe_length_m") is None:
            raise ValueError(
                "Both 'pipe_diameter_m' and 'pipe_length_m' must be provided together"
            )
        diam_m = _require_float_in_range(
            p["pipe_diameter_m"], "pipe_diameter_m", min_val=0.0
        )
        length_m = _require_float_in_range(
            p["pipe_length_m"], "pipe_length_m", min_val=0.0
        )
        v_geom_m3 = 0.25 * math.pi * diam_m * diam_m * length_m
    else:
        v_geom_m3 = 0.0

    p_min_bar = _require_float_in_range(
        p.get("p_min_bar", _DEFAULT_P_MIN_BAR),
        "p_min_bar",
        min_val=0.0,
        min_inclusive=False,
    )
    p_max_bar = _require_float_in_range(
        p.get("p_max_bar", _DEFAULT_P_MAX_BAR),
        "p_max_bar",
        min_val=p_min_bar,
    )
    raw_p_init = p.get("p_init_bar")
    p_init_bar = (
        0.5 * (p_min_bar + p_max_bar)
        if raw_p_init is None
        else _require_float_in_range(
            raw_p_init, "p_init_bar", min_val=p_min_bar, max_val=p_max_bar
        )
    )
    pipe_temp_c = _require_float_in_range(
        p.get("pipe_temperature_c", _DEFAULT_PIPE_TEMP_C),
        "pipe_temperature_c",
        min_val=-273.15,
        min_inclusive=False,
    )
    pipe_temp_k = pipe_temp_c + 273.15
    pipe_z = _require_float_in_range(
        p.get("pipe_compressibility_z", _DEFAULT_PIPE_Z),
        "pipe_compressibility_z",
        min_val=0.1,
        max_val=1.5,
    )
    raw_lp_flow = p.get("linepack_max_flow_kw_th")
    lp_max_flow_kw = (
        None
        if raw_lp_flow is None
        else _require_float_in_range(
            raw_lp_flow, "linepack_max_flow_kw_th", min_val=0.0
        )
    )
    comp_kwh_per_kwh_th = _require_float_in_range(
        p.get("compression_kwh_per_kwh_th", _DEFAULT_COMPRESSION_KWH_PER_KWH_TH),
        "compression_kwh_per_kwh_th",
        min_val=0.0,
    )
    enforce_terminal_lp = _require_bool(
        p.get("enforce_terminal_linepack", True), "enforce_terminal_linepack"
    )

    # Exact real-gas pipeline linepack volume & energy conversion:
    #   V_std = V_geom * (p / p_std) * (T_std / (T_pipe * Z_pipe))
    #   E_lp  = V_std * LHV_base [kWh_th]
    energy_per_bar_kwh = (
        v_geom_m3
        * (1.0 / _P_STD_BAR)
        * (ref.t_meter_k / (pipe_temp_k * pipe_z))
        * base_lhv_kwh_nm3
    )
    lp_min_kwh = energy_per_bar_kwh * p_min_bar
    lp_max_kwh = energy_per_bar_kwh * p_max_bar
    lp_init_kwh = energy_per_bar_kwh * p_init_bar
    lp_usable_kwh = lp_max_kwh - lp_min_kwh

    # 5. Determine grid-compliant Sabatier SNG composition (pure CH4 for H-gas,
    #    N2-ballasted CH4 centered in [w_min, w_max] for L-gas where CH4 > w_max).
    pure_ch4_comp: dict[str, float] = {
        "CH4": 1.0,
        "H2": 0.0,
        "CO2": 0.0,
        "N2": 0.0,
        "C2H6": 0.0,
        "C3H8": 0.0,
    }
    ch4_wobbe = _eval_iso6976_core(pure_ch4_comp, ref).wobbe_s_real_mj_nm3
    if ch4_wobbe > w_max:
        target_sng_wobbe = 0.5 * (w_min + w_max)
        sng_n2_ballast, sng_comp = _solve_n2_ballast_for_ch4(target_sng_wobbe, ref)
    else:
        sng_n2_ballast = 0.0
        sng_comp = pure_ch4_comp

    # Safe H2 injection ceiling that stays Wobbe-compliant across the full
    # convex hull of base natural gas and Sabatier SNG (accounts for Jensen's
    # inequality on 1/sqrt(d) when mixing carriers of different densities).
    sng_ok, f_inj_max_sng, _ = _solve_max_h2_fraction_core(
        sng_comp, ref, w_min, w_max, h2_max
    )
    if p_sabatier_h2_max_kw > 0.0 and sng_ok:
        f_inj_max_effective = min(f_inj_max_base, f_inj_max_sng)
        for lam in (0.25, 0.50, 0.75):
            hull_comp = {
                comp: math.fsum(((1.0 - lam) * base_comp[comp], lam * sng_comp[comp]))
                for comp in GAS_COMPONENTS
            }
            hull_ok, f_hull, _ = _solve_max_h2_fraction_core(
                hull_comp, ref, w_min, w_max, h2_max
            )
            if hull_ok:
                f_inj_max_effective = min(f_inj_max_effective, f_hull)
            else:
                f_inj_max_effective = 0.0
    else:
        f_inj_max_effective = f_inj_max_base

    phi_e_h2_max = _h2_energy_fraction_lhv(base_comp, f_inj_max_effective, ref)
    if p_sabatier_h2_max_kw > 0.0 and sng_ok:
        phi_e_h2_max = min(
            phi_e_h2_max, _h2_energy_fraction_lhv(sng_comp, f_inj_max_effective, ref)
        )

    # Sabatier unit conversion factors (per kWh_th LHV of CH4 produced)
    eta_sab = _ETA_SABATIER_THERMO_MAX * sab_conv_eff
    eta_p2sng = eta_elec * eta_sab
    co2_cost_per_kwh_ch4 = _CO2_TONNES_PER_KWH_CH4_LHV * co2_price_eur_per_t
    heat_rec_kwh_per_kwh_ch4 = _EXOTHERMIC_KWH_PER_KWH_CH4_LHV * eta_heat_rec
    heat_credit_per_kwh_ch4 = heat_rec_kwh_per_kwh_ch4 * heat_credit_eur_per_kwh

    # 6. Stage 1 — Local merit-order dispatch (Direct H2 -> Sabatier SNG -> NatGas)
    elec_cap_step_kwh = p_elec_max_kw * dt_hours
    sab_h2_cap_step_kwh = p_sabatier_h2_max_kw * dt_hours

    h2_direct_kwh = [0.0] * n_steps
    sng_to_demand_kwh = [0.0] * n_steps
    natgas_to_demand_kwh = [0.0] * n_steps

    elec_res_used_kwh = [0.0] * n_steps
    elec_grid_elec_kwh = [0.0] * n_steps

    res_rem_kwh = list(curtailed_res_kwh)
    elec_cap_rem_kwh = [elec_cap_step_kwh] * n_steps
    sab_h2_rem_kwh = [sab_h2_cap_step_kwh] * n_steps

    for t in range(n_steps):
        demand_t = gas_demand_kwh[t]
        g_price = gas_prices[t]
        e_price = elec_prices[t]
        natgas_rem_t = demand_t

        # Ordered electricity tranches for electrolyser at step t
        if elec_cap_step_kwh > _EPS:
            if e_price >= 0.0:
                res_tranche = min(res_rem_kwh[t], elec_cap_step_kwh)
                grid_tranche = max(0.0, elec_cap_step_kwh - res_tranche)
                el_tranches: list[tuple[float, float, bool]] = []
                if res_tranche > _EPS:
                    el_tranches.append((0.0, res_tranche, True))
                if grid_tranche > _EPS:
                    el_tranches.append((e_price, grid_tranche, False))
            else:
                el_tranches = [(e_price, elec_cap_step_kwh, False)]
        else:
            el_tranches = []

        # 6a. Direct H2 blending (priority up to exact Wobbe/vol% ceiling)
        h2_dir_cap_t = phi_e_h2_max * demand_t
        h2_dir_rem_t = h2_dir_cap_t
        rem_tranches: list[tuple[float, float, bool]] = []

        for c_el, cap_el, is_res in el_tranches:
            c_h2_dir = c_el / eta_elec
            used_el = 0.0
            if (
                h2_dir_rem_t > _EPS
                and natgas_rem_t > _EPS
                and c_h2_dir < g_price - _EPS
            ):
                max_h2 = min(h2_dir_rem_t, natgas_rem_t, cap_el * eta_elec)
                used_el = max_h2 / eta_elec
                h2_direct_kwh[t] += max_h2
                h2_dir_rem_t -= max_h2
                natgas_rem_t -= max_h2
                if is_res:
                    elec_res_used_kwh[t] += used_el
                    res_rem_kwh[t] = max(0.0, res_rem_kwh[t] - used_el)
                else:
                    elec_grid_elec_kwh[t] += used_el
                elec_cap_rem_kwh[t] = max(0.0, elec_cap_rem_kwh[t] - used_el)
            leftover = cap_el - used_el
            if leftover > _EPS:
                rem_tranches.append((c_el, leftover, is_res))

        # 6b. Overflow H2 -> Sabatier methanation meeting remaining gas demand
        if sab_h2_rem_kwh[t] > _EPS and natgas_rem_t > _EPS and sng_ok:
            for c_el, cap_el, is_res in rem_tranches:
                c_sng = math.fsum(
                    (c_el / eta_p2sng, co2_cost_per_kwh_ch4, -heat_credit_per_kwh_ch4)
                )
                if (
                    c_sng < g_price - _EPS
                    and sab_h2_rem_kwh[t] > _EPS
                    and natgas_rem_t > _EPS
                ):
                    max_sng = min(
                        natgas_rem_t,
                        sab_h2_rem_kwh[t] * eta_sab,
                        cap_el * eta_p2sng,
                    )
                    used_el = max_sng / eta_p2sng
                    used_h2 = max_sng / eta_sab
                    sng_to_demand_kwh[t] += max_sng
                    natgas_rem_t -= max_sng
                    sab_h2_rem_kwh[t] = max(0.0, sab_h2_rem_kwh[t] - used_h2)
                    if is_res:
                        elec_res_used_kwh[t] += used_el
                        res_rem_kwh[t] = max(0.0, res_rem_kwh[t] - used_el)
                    else:
                        elec_grid_elec_kwh[t] += used_el
                    elec_cap_rem_kwh[t] = max(0.0, elec_cap_rem_kwh[t] - used_el)

        natgas_to_demand_kwh[t] = natgas_rem_t

    # 7. Stage 2 — Exact O(T log T) 1D Convex Bellman DP Linepack Arbitrage
    sng_to_lp_kwh = [0.0] * n_steps
    natgas_to_lp_kwh = [0.0] * n_steps
    lp_discharge_kwh = [0.0] * n_steps

    if lp_usable_kwh > _EPS:
        step_flow_cap = (
            lp_usable_kwh
            if lp_max_flow_kw is None
            else min(lp_usable_kwh, lp_max_flow_kw * dt_hours)
        )
        # Only enable Sabatier linepack charging if SNG is grid-compliant
        sab_rem_for_lp = list(sab_h2_rem_kwh) if sng_ok else [0.0] * n_steps

        dp_res, dp_grid, dp_ng, dp_dis = _solve_linepack_bellman_dp(
            tank_capacity_kwh=lp_usable_kwh,
            x_init_kwh=lp_init_kwh - lp_min_kwh,
            step_flow_cap_kwh=step_flow_cap,
            enforce_terminal=enforce_terminal_lp,
            gas_prices=gas_prices,
            elec_prices=elec_prices,
            natgas_displaceable_kwh=natgas_to_demand_kwh,
            res_rem_kwh=res_rem_kwh,
            elec_cap_rem_kwh=elec_cap_rem_kwh,
            sab_h2_rem_kwh=sab_rem_for_lp,
            eta_elec=eta_elec,
            eta_sab=eta_sab,
            co2_cost_per_kwh_ch4=co2_cost_per_kwh_ch4,
            heat_credit_per_kwh_ch4=heat_credit_per_kwh_ch4,
            comp_kwh_per_kwh_th=comp_kwh_per_kwh_th,
        )
        for t in range(n_steps):
            res_sng_t = dp_res[t]
            grid_sng_t = dp_grid[t]
            sng_to_lp_kwh[t] = math.fsum((res_sng_t, grid_sng_t))
            natgas_to_lp_kwh[t] = dp_ng[t]
            lp_discharge_kwh[t] = dp_dis[t]
            if res_sng_t > _EPS:
                elec_res_used_kwh[t] += res_sng_t / eta_p2sng
            if grid_sng_t > _EPS:
                elec_grid_elec_kwh[t] += grid_sng_t / eta_p2sng

    # 8. Exact per-timestep accounting, ISO 6976 verification, and mass/energy balances
    sng_produced_kwh: list[float] = []
    natgas_import_kwh: list[float] = []
    lp_charge_kwh: list[float] = []
    lp_inventory_kwh: list[float] = []
    lp_pressure_bar: list[float] = []
    electrolyser_power_kw: list[float] = []
    curtailed_res_used_kw: list[float] = []
    grid_elec_used_kw: list[float] = []
    compression_elec_kwh: list[float] = []
    waste_heat_rec_kwh: list[float] = []
    co2_consumed_kg: list[float] = []
    wobbe_series: list[float] = []
    h2_vol_series: list[float] = []
    step_net_cost_eur: list[float] = []

    elec_cost_terms: list[float] = []
    gas_cost_terms: list[float] = []
    co2_cost_terms: list[float] = []
    heat_rev_terms: list[float] = []
    baseline_cost_terms: list[float] = []
    electrolyser_input_terms: list[float] = []
    grid_total_elec_terms: list[float] = []
    h2_to_sab_kwh_terms: list[float] = []
    ch4_kg_terms: list[float] = []
    h2o_kg_terms: list[float] = []
    h2_sab_unconv_kg_terms: list[float] = []

    is_25 = ref.key == "25_0"
    lhv_mol_h2_ref = (
        _COMPONENTS["H2"].lhv_mol_25_kj if is_25 else _COMPONENTS["H2"].lhv_mol_15_kj
    )
    lhv_mol_base_ref = base_ev.lhv_mol_kj
    lhv_mol_sng_ref = _eval_iso6976_core(sng_comp, ref).lhv_mol_kj

    co2_kg_per_kwh_ch4 = _CO2_TONNES_PER_KWH_CH4_LHV * 1000.0
    ch4_kg_per_kwh_ch4 = (
        _N_CH4_MOL_PER_KWH_LHV * _COMPONENTS["CH4"].molar_mass_g_mol / 1000.0
    )
    h2o_kg_per_kwh_ch4 = (2.0 * _N_CH4_MOL_PER_KWH_LHV * _M_H2O_G_PER_MOL) / 1000.0
    h2_kg_per_kwh_h2 = (
        (3600.0 / _LHV_MOL_H2_25_KJ) * _COMPONENTS["H2"].molar_mass_g_mol / 1000.0
    )

    lp_delta_sum = 0.0
    lp_delta_comp = 0.0
    wobbe_compliant_all = True
    h2_vol_compliant_all = True
    pressure_compliant_all = True
    min_pressure = p_init_bar
    max_pressure = p_init_bar
    min_wobbe = math.inf
    max_wobbe = -math.inf
    max_h2_vol = 0.0

    for t in range(n_steps):
        demand_t = gas_demand_kwh[t]
        h2_dir_t = h2_direct_kwh[t]
        sng_dem_t = sng_to_demand_kwh[t]
        sng_lp_t = sng_to_lp_kwh[t]
        sng_tot_t = math.fsum((sng_dem_t, sng_lp_t))
        ng_dem_t = natgas_to_demand_kwh[t]
        ng_lp_t = natgas_to_lp_kwh[t]
        ng_imp_t = math.fsum((ng_dem_t, ng_lp_t))
        lp_ch_t = math.fsum((sng_lp_t, ng_lp_t))
        lp_dis_t = lp_discharge_kwh[t]

        sng_produced_kwh.append(sng_tot_t)
        natgas_import_kwh.append(ng_imp_t)
        lp_charge_kwh.append(lp_ch_t)

        # Drift-free O(1) Neumaier compensated cumulative linepack inventory
        delta_t = lp_ch_t - lp_dis_t
        tmp_sum = lp_delta_sum + delta_t
        if abs(lp_delta_sum) >= abs(delta_t):
            lp_delta_comp += (lp_delta_sum - tmp_sum) + delta_t
        else:
            lp_delta_comp += (delta_t - tmp_sum) + lp_delta_sum
        lp_delta_sum = tmp_sum
        inv_t = math.fsum((lp_init_kwh, lp_delta_sum, lp_delta_comp))
        if lp_usable_kwh > _EPS:
            p_t = p_min_bar + ((inv_t - lp_min_kwh) / lp_usable_kwh) * (
                p_max_bar - p_min_bar
            )
        else:
            p_t = p_init_bar
        lp_inventory_kwh.append(inv_t)
        lp_pressure_bar.append(p_t)
        if p_t < min_pressure:
            min_pressure = p_t
        if p_t > max_pressure:
            max_pressure = p_t
        if p_t < p_min_bar - 1e-6 or p_t > p_max_bar + 1e-6:
            pressure_compliant_all = False

        # Electricity, compression, CO2, and Sabatier waste heat
        comp_el_t = lp_ch_t * comp_kwh_per_kwh_th
        elec_in_t = math.fsum((elec_res_used_kwh[t], elec_grid_elec_kwh[t]))
        grid_tot_t = math.fsum((elec_grid_elec_kwh[t], comp_el_t))

        electrolyser_input_terms.append(elec_in_t)
        grid_total_elec_terms.append(grid_tot_t)
        electrolyser_power_kw.append(elec_in_t / dt_hours)
        curtailed_res_used_kw.append(elec_res_used_kwh[t] / dt_hours)
        grid_elec_used_kw.append(grid_tot_t / dt_hours)
        compression_elec_kwh.append(comp_el_t)

        h2_sab_t = sng_tot_t / eta_sab if sng_tot_t > 0.0 else 0.0
        h2_to_sab_kwh_terms.append(h2_sab_t)
        heat_rec_t = sng_tot_t * heat_rec_kwh_per_kwh_ch4
        co2_t = sng_tot_t * co2_kg_per_kwh_ch4
        waste_heat_rec_kwh.append(heat_rec_t)
        co2_consumed_kg.append(co2_t)
        ch4_kg_terms.append(sng_tot_t * ch4_kg_per_kwh_ch4)
        h2o_kg_terms.append(sng_tot_t * h2o_kg_per_kwh_ch4)
        h2_sab_unconv_kg_terms.append(
            h2_sab_t * (1.0 - sab_conv_eff) * h2_kg_per_kwh_h2
        )

        # Exact ISO 6976 evaluation of the delivered gas blend at step t
        if demand_t <= _EPS:
            w_t = base_ev.wobbe_s_real_mj_nm3
            h2_v_t = base_comp["H2"]
        else:
            n_base_t = math.fsum((ng_dem_t, lp_dis_t)) * 3600.0 / lhv_mol_base_ref
            n_sng_t = (
                (sng_dem_t * 3600.0 / lhv_mol_sng_ref) if sng_dem_t > _EPS else 0.0
            )
            n_h2_t = (h2_dir_t * 3600.0 / lhv_mol_h2_ref) if h2_dir_t > _EPS else 0.0
            n_tot_t = math.fsum((n_base_t, n_sng_t, n_h2_t))
            if n_tot_t <= _EPS:
                w_t = base_ev.wobbe_s_real_mj_nm3
                h2_v_t = base_comp["H2"]
            else:
                step_comp = {
                    comp: math.fsum(
                        (
                            n_base_t * base_comp[comp],
                            n_sng_t * sng_comp[comp],
                            n_h2_t if comp == "H2" else 0.0,
                        )
                    )
                    / n_tot_t
                    for comp in GAS_COMPONENTS
                }
                step_ev = _eval_iso6976_core(step_comp, ref)
                w_t = step_ev.wobbe_s_real_mj_nm3
                h2_v_t = step_comp["H2"]

        wobbe_series.append(w_t)
        h2_vol_series.append(h2_v_t)
        if w_t < min_wobbe:
            min_wobbe = w_t
        if w_t > max_wobbe:
            max_wobbe = w_t
        if h2_v_t > max_h2_vol:
            max_h2_vol = h2_v_t
        if w_t < w_min - 1e-6 or w_t > w_max + 1e-6:
            wobbe_compliant_all = False
        if h2_v_t > h2_max + 1e-6:
            h2_vol_compliant_all = False

        # Step economics
        e_cost_t = grid_tot_t * elec_prices[t]
        g_cost_t = ng_imp_t * gas_prices[t]
        c_cost_t = (co2_t / 1000.0) * co2_price_eur_per_t
        h_rev_t = heat_rec_t * heat_credit_eur_per_kwh
        net_t = math.fsum((e_cost_t, g_cost_t, c_cost_t, -h_rev_t))

        elec_cost_terms.append(e_cost_t)
        gas_cost_terms.append(g_cost_t)
        co2_cost_terms.append(c_cost_t)
        heat_rev_terms.append(h_rev_t)
        step_net_cost_eur.append(net_t)
        baseline_cost_terms.append(demand_t * gas_prices[t])

    # 9. Cumulative KPIs & exact conservation checks via math.fsum
    baseline_cost_eur = math.fsum(baseline_cost_terms)
    elec_cost_eur = math.fsum(elec_cost_terms)
    gas_import_cost_eur = math.fsum(gas_cost_terms)
    co2_cost_eur = math.fsum(co2_cost_terms)
    heat_rev_eur = math.fsum(heat_rev_terms)
    total_net_cost_eur = math.fsum(
        (elec_cost_eur, gas_import_cost_eur, co2_cost_eur, -heat_rev_eur)
    )
    net_savings_eur = baseline_cost_eur - total_net_cost_eur
    savings_pct = (
        (100.0 * net_savings_eur / baseline_cost_eur)
        if abs(baseline_cost_eur) > _EPS
        else 0.0
    )

    total_gas_demand = math.fsum(gas_demand_kwh)
    total_natgas_import = math.fsum(natgas_import_kwh)
    total_h2_direct = math.fsum(h2_direct_kwh)
    total_sng = math.fsum(sng_produced_kwh)
    total_p2g_gas = math.fsum((total_h2_direct, total_sng))
    total_elec_in = math.fsum(electrolyser_input_terms)
    total_res_used = math.fsum(elec_res_used_kwh)
    total_grid_elec = math.fsum(grid_total_elec_terms)
    total_comp_elec = math.fsum(compression_elec_kwh)
    total_waste_heat = math.fsum(waste_heat_rec_kwh)

    total_h2_to_sab_kwh = math.fsum(h2_to_sab_kwh_terms)
    total_h2_direct_kg = total_h2_direct * h2_kg_per_kwh_h2
    total_h2_to_sab_kg = total_h2_to_sab_kwh * h2_kg_per_kwh_h2
    total_h2_produced_kg = math.fsum((total_h2_direct_kg, total_h2_to_sab_kg))
    total_co2_kg = math.fsum(co2_consumed_kg)
    total_ch4_kg = math.fsum(ch4_kg_terms)
    total_h2o_kg = math.fsum(h2o_kg_terms)
    total_h2_sab_unconv_kg = math.fsum(h2_sab_unconv_kg_terms)

    total_lp_charged = math.fsum(lp_charge_kwh)
    total_lp_discharged = math.fsum(lp_discharge_kwh)
    lp_final_kwh = lp_inventory_kwh[-1]
    lp_delta_kwh = lp_final_kwh - lp_init_kwh

    gas_balance_err = math.fsum(
        (
            total_natgas_import,
            total_h2_direct,
            total_sng,
            -lp_delta_kwh,
            -total_gas_demand,
        )
    )
    lp_balance_err = lp_delta_kwh - (total_lp_charged - total_lp_discharged)
    sabatier_mass_err = math.fsum((total_h2_to_sab_kg, total_co2_kg)) - math.fsum(
        (total_ch4_kg, total_h2o_kg, total_h2_sab_unconv_kg)
    )
    electrolyser_energy_err = (total_elec_in * eta_elec) - math.fsum(
        (total_h2_direct, total_h2_to_sab_kwh)
    )

    return {
        "metadata": {
            "n_steps": n_steps,
            "dt_hours": dt_hours,
            "grid_spec": grid_spec,
            "reference_condition": ref.key,
            "wobbe_min_mj_nm3": w_min,
            "wobbe_max_mj_nm3": w_max,
            "h2_max_vol_fraction": h2_max,
            "max_h2_injection_fraction": f_inj_max_effective,
            "max_h2_energy_fraction_lhv": phi_e_h2_max,
            "binding_blend_constraint": binding_blend,
            "sng_n2_ballast_fraction": sng_n2_ballast,
            "pipe_geometric_volume_m3": v_geom_m3,
            "linepack_min_kwh": lp_min_kwh,
            "linepack_max_kwh": lp_max_kwh,
            "linepack_usable_kwh": lp_usable_kwh,
            "linepack_init_kwh": lp_init_kwh,
            "linepack_init_pressure_bar": p_init_bar,
            "enforce_terminal_linepack": enforce_terminal_lp,
        },
        "kpis": {
            "baseline_gas_only_cost_eur": baseline_cost_eur,
            "total_net_cost_eur": total_net_cost_eur,
            "net_savings_eur": net_savings_eur,
            "savings_pct": savings_pct,
            "electricity_cost_eur": elec_cost_eur,
            "gas_import_cost_eur": gas_import_cost_eur,
            "co2_feedstock_cost_eur": co2_cost_eur,
            "waste_heat_revenue_eur": heat_rev_eur,
            "total_gas_demand_kwh_th": total_gas_demand,
            "total_natgas_import_kwh_th": total_natgas_import,
            "total_h2_direct_kwh_lhv": total_h2_direct,
            "total_sng_kwh_lhv": total_sng,
            "total_p2g_gas_kwh_th": total_p2g_gas,
            "total_electrolyser_input_kwh": total_elec_in,
            "total_curtailed_res_used_kwh": total_res_used,
            "total_grid_elec_used_kwh": total_grid_elec,
            "total_compression_elec_kwh": total_comp_elec,
            "total_waste_heat_recovered_kwh": total_waste_heat,
            "total_h2_produced_kg": total_h2_produced_kg,
            "total_h2_direct_kg": total_h2_direct_kg,
            "total_h2_to_sabatier_kg": total_h2_to_sab_kg,
            "total_co2_consumed_kg": total_co2_kg,
            "total_ch4_produced_kg": total_ch4_kg,
            "total_h2o_produced_kg": total_h2o_kg,
            "total_linepack_charged_kwh": total_lp_charged,
            "total_linepack_discharged_kwh": total_lp_discharged,
            "linepack_initial_kwh": lp_init_kwh,
            "linepack_final_kwh": lp_final_kwh,
            "linepack_delta_kwh": lp_delta_kwh,
            "min_pressure_bar": min_pressure,
            "max_pressure_bar": max_pressure,
            "min_wobbe_superior_mj_nm3": min_wobbe,
            "max_wobbe_superior_mj_nm3": max_wobbe,
            "max_h2_vol_fraction_observed": max_h2_vol,
            "wobbe_compliant_all_steps": wobbe_compliant_all,
            "h2_vol_compliant_all_steps": h2_vol_compliant_all,
            "pressure_compliant_all_steps": pressure_compliant_all,
            "all_constraints_compliant": (
                wobbe_compliant_all and h2_vol_compliant_all and pressure_compliant_all
            ),
            "gas_energy_balance_error_kwh": gas_balance_err,
            "linepack_balance_error_kwh": lp_balance_err,
            "sabatier_mass_balance_error_kg": sabatier_mass_err,
            "electrolyser_energy_balance_error_kwh": electrolyser_energy_err,
        },
        "timeseries": {
            "gas_demand_kwh_th": gas_demand_kwh,
            "natgas_import_kwh_th": natgas_import_kwh,
            "h2_direct_kwh_lhv": h2_direct_kwh,
            "sng_produced_kwh_lhv": sng_produced_kwh,
            "sng_to_demand_kwh_lhv": sng_to_demand_kwh,
            "sng_to_linepack_kwh_lhv": sng_to_lp_kwh,
            "electrolyser_power_kw": electrolyser_power_kw,
            "curtailed_res_used_kw": curtailed_res_used_kw,
            "grid_elec_used_kw": grid_elec_used_kw,
            "compression_elec_kwh": compression_elec_kwh,
            "waste_heat_recovered_kwh": waste_heat_rec_kwh,
            "co2_consumed_kg": co2_consumed_kg,
            "linepack_charge_kwh": lp_charge_kwh,
            "linepack_discharge_kwh": lp_discharge_kwh,
            "linepack_inventory_kwh": lp_inventory_kwh,
            "linepack_pressure_bar": lp_pressure_bar,
            "wobbe_superior_mj_nm3": wobbe_series,
            "h2_vol_fraction": h2_vol_series,
            "step_net_cost_eur": step_net_cost_eur,
        },
    }
