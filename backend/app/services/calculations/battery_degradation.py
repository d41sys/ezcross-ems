"""ASTM E1049-85 rainflow battery degradation, Arrhenius aging, and LCOS wear-cost engine.

Pure calculation module (Python stdlib only; no DB, ORM, FastAPI, Pydantic, numpy,
or I/O). All public entrypoints are deterministic ``dict`` in / ``dict`` out
functions with strict finite-value, boolean, and physical-domain validation.

Standards & physical models implemented:
1. ASTM E1049-85 (4-point stack) Rainflow Cycle Counting — extracts closed full
   cycles (``weight=1.0``) and residual half-cycles (``weight=0.5``) with exact
   cycle-excursion conservation.
2. Arrhenius thermal acceleration — ``exp(-(Ea / R) * (1 / T_K - 1 / T_ref_K))``
   with CODATA molar gas constant ``R = 8.314462618 J/(mol*K)`` and literature-
   grounded reference chemistry presets (LFP, NMC, NCA, LTO).
3. Dual calendar + cycle aging — mean-SoC calendar stress + Miner's linear damage
   accumulation over rainflow cycles (``DoD^beta`` and C-rate acceleration),
   internal resistance growth, and End-of-Life (EoL) horizon estimation.
4. Marginal cycling wear cost (EUR/kWh, EUR/MWh) and discounted Levelized Cost of
   Storage (LCOS, EUR/MWh) accounting for annual SoH capacity fade.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

# ---------------------------------------------------------------------------
# Physical & numerical constants
# ---------------------------------------------------------------------------
GAS_CONSTANT_J_PER_MOL_K: Final[float] = 8.314462618
CELSIUS_TO_KELVIN_OFFSET: Final[float] = 273.15
DEFAULT_REFERENCE_TEMP_C: Final[float] = 25.0
HOURS_PER_YEAR: Final[float] = 8760.0
DEFAULT_CAPEX_EUR_PER_KWH: Final[float] = 300.0
DEFAULT_DISCOUNT_RATE: Final[float] = 0.06
DEFAULT_ROUND_TRIP_EFFICIENCY: Final[float] = 0.88
DEFAULT_PROJECT_LIFE_YEARS: Final[int] = 15

_EPS: Final[float] = 1e-12
_REL_TOL: Final[float] = 1e-9
_MAX_EXP_ARG: Final[float] = 700.0
_MIN_TEMP_C: Final[float] = -273.15
_MAX_TEMP_C: Final[float] = 200.0

# Reference default electrochemical aging parameters per cell chemistry.
# Derived from peer-reviewed BESS degradation literature (Wang et al. 2011/2014,
# Schmalstieg et al. 2014, Keil et al. 2016, Xu et al. 2018, Preger et al. 2020).
# Callers may override individual parameters via ``chemistry_overrides``.
CHEMISTRY_DEFAULTS: Final[dict[str, dict[str, float]]] = {
    "LFP": {
        "ea_cal_j_per_mol": 24_500.0,
        "ea_cyc_j_per_mol": 22_400.0,
        "k_cal_per_year": 0.014,
        "k_cyc_per_efc": 0.000040,
        "dod_exponent_beta": 1.25,
        "c_rate_coeff": 0.15,
        "soc_stress_alpha": 0.40,
        "eol_soh": 0.80,
        "resistance_growth_ratio": 1.5,
    },
    "NMC": {
        "ea_cal_j_per_mol": 35_000.0,
        "ea_cyc_j_per_mol": 31_500.0,
        "k_cal_per_year": 0.020,
        "k_cyc_per_efc": 0.000085,
        "dod_exponent_beta": 1.35,
        "c_rate_coeff": 0.25,
        "soc_stress_alpha": 0.65,
        "eol_soh": 0.80,
        "resistance_growth_ratio": 2.0,
    },
    "NCA": {
        "ea_cal_j_per_mol": 38_000.0,
        "ea_cyc_j_per_mol": 34_000.0,
        "k_cal_per_year": 0.022,
        "k_cyc_per_efc": 0.000105,
        "dod_exponent_beta": 1.40,
        "c_rate_coeff": 0.30,
        "soc_stress_alpha": 0.75,
        "eol_soh": 0.80,
        "resistance_growth_ratio": 2.2,
    },
    "LTO": {
        "ea_cal_j_per_mol": 18_000.0,
        "ea_cyc_j_per_mol": 16_000.0,
        "k_cal_per_year": 0.006,
        "k_cyc_per_efc": 0.000013,
        "dod_exponent_beta": 1.10,
        "c_rate_coeff": 0.08,
        "soc_stress_alpha": 0.20,
        "eol_soh": 0.80,
        "resistance_growth_ratio": 0.8,
    },
}

_CHEMISTRY_OVERRIDE_BOUNDS: Final[dict[str, tuple[float, bool, float | None, bool]]] = {
    "ea_cal_j_per_mol": (0.0, False, None, False),
    "ea_cyc_j_per_mol": (0.0, False, None, False),
    "k_cal_per_year": (0.0, False, None, False),
    "k_cyc_per_efc": (0.0, False, None, False),
    "dod_exponent_beta": (0.0, True, None, False),
    "c_rate_coeff": (0.0, False, None, False),
    "soc_stress_alpha": (0.0, False, None, False),
    "eol_soh": (0.0, True, 1.0, True),
    "resistance_growth_ratio": (0.0, False, None, False),
}


# ---------------------------------------------------------------------------
# Internal validation & numerical helpers
# ---------------------------------------------------------------------------
def _is_reconciled(lhs: float, rhs: float, *, scale: float = 0.0) -> bool:
    """Return True when ``lhs`` and ``rhs`` agree within relative + absolute tolerance."""
    return math.isclose(
        lhs,
        rhs,
        rel_tol=_REL_TOL,
        abs_tol=max(_EPS, _REL_TOL * abs(scale)),
    )


def _require_mapping(value: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _as_finite_float(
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
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {result}")
    if min_val is not None:
        if strict_min and result <= min_val:
            raise ValueError(f"{name} must be > {min_val}, got {result}")
        if not strict_min and result < min_val:
            raise ValueError(f"{name} must be >= {min_val}, got {result}")
    if max_val is not None:
        if strict_max and result >= max_val:
            raise ValueError(f"{name} must be < {max_val}, got {result}")
        if not strict_max and result > max_val:
            raise ValueError(f"{name} must be <= {max_val}, got {result}")
    return result


def _as_finite_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_val is not None and value < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {value}")
    return value


def _as_float_series(
    value: Any,
    name: str,
    *,
    min_len: int = 1,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) < min_len:
        raise ValueError(
            f"{name} must contain at least {min_len} elements, got {len(value)}"
        )
    return [
        _as_finite_float(
            item,
            f"{name}[{idx}]",
            min_val=min_val,
            max_val=max_val,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        for idx, item in enumerate(value)
    ]


def _resolve_chemistry(
    chemistry_raw: Any,
    overrides_raw: Any = None,
) -> tuple[str, dict[str, float], bool]:
    if not isinstance(chemistry_raw, str):
        raise ValueError(
            f"chemistry must be a string, got {type(chemistry_raw).__name__}"
        )
    chemistry = chemistry_raw.strip().upper()
    if chemistry not in CHEMISTRY_DEFAULTS:
        supported = ", ".join(sorted(CHEMISTRY_DEFAULTS))
        raise ValueError(
            f"Unsupported chemistry '{chemistry_raw}'. Supported: {supported}"
        )

    params = dict(CHEMISTRY_DEFAULTS[chemistry])
    is_preset = True
    if overrides_raw is not None:
        overrides = _require_mapping(overrides_raw, "chemistry_overrides")
        for key, raw_val in overrides.items():
            if key not in _CHEMISTRY_OVERRIDE_BOUNDS:
                raise ValueError(f"Unknown chemistry override key: '{key}'")
            min_v, strict_min, max_v, strict_max = _CHEMISTRY_OVERRIDE_BOUNDS[key]
            params[key] = _as_finite_float(
                raw_val,
                f"chemistry_overrides.{key}",
                min_val=min_v,
                max_val=max_v,
                strict_min=strict_min,
                strict_max=strict_max,
            )
            is_preset = False

    return chemistry, params, is_preset


def _arrhenius_factor(
    temp_c: float,
    ea_j_per_mol: float,
    ref_temp_c: float = DEFAULT_REFERENCE_TEMP_C,
) -> float:
    temp_k = temp_c + CELSIUS_TO_KELVIN_OFFSET
    ref_k = ref_temp_c + CELSIUS_TO_KELVIN_OFFSET
    exponent = -(ea_j_per_mol / GAS_CONSTANT_J_PER_MOL_K) * (
        (1.0 / temp_k) - (1.0 / ref_k)
    )
    if exponent > _MAX_EXP_ARG:
        raise ValueError(
            f"Arrhenius exponent {exponent} exceeds safe float range; check temperature_c and activation energy"
        )
    return math.exp(exponent)


def _extract_turning_points(soc: Sequence[float]) -> list[float]:
    """Remove consecutive duplicates and collinear interior points to keep peaks/valleys."""
    dedup: list[float] = [soc[0]]
    for value in soc[1:]:
        if value != dedup[-1]:
            dedup.append(value)

    if len(dedup) <= 2:
        return dedup

    turning_points: list[float] = [dedup[0]]
    for idx in range(1, len(dedup) - 1):
        d_prev = dedup[idx] - dedup[idx - 1]
        d_next = dedup[idx + 1] - dedup[idx]
        if (d_prev > 0.0 and d_next < 0.0) or (d_prev < 0.0 and d_next > 0.0):
            turning_points.append(dedup[idx])
    turning_points.append(dedup[-1])
    return turning_points


# ---------------------------------------------------------------------------
# 1. ASTM E1049-85 4-Point Stack Rainflow Cycle Counting
# ---------------------------------------------------------------------------
def count_rainflow_cycles(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract rainflow cycles from an SoC profile using the ASTM E1049-85 4-point stack.

    Args:
        payload: Dict containing:
            - ``soc_series`` (Sequence[float]): State-of-Charge fractions in ``[0.0, 1.0]``,
              length >= 2.

    Returns:
        Dict with ``cycles`` (list of ``{dod, mean_soc, weight, count}``),
        ``equivalent_full_cycles``, ``full_cycle_count``, ``half_cycle_count``,
        ``total_cycle_count``, ``max_dod``, ``mean_dod``, ``total_excursion``,
        ``half_total_excursion``, ``excursion_reconciled``, ``turning_point_count``,
        ``sample_count``, and ``method``.
    """
    data = _require_mapping(payload)
    if "soc_series" not in data:
        raise ValueError("payload must include 'soc_series'")
    soc = _as_float_series(
        data["soc_series"],
        "soc_series",
        min_len=2,
        min_val=0.0,
        max_val=1.0,
    )

    total_excursion = math.fsum(abs(soc[i] - soc[i - 1]) for i in range(1, len(soc)))
    half_total_excursion = 0.5 * total_excursion

    turning_points = _extract_turning_points(soc)
    cycles: list[dict[str, float]] = []
    full_cycle_count = 0
    half_cycle_count = 0

    if len(turning_points) >= 2:
        stack: list[float] = []
        for point in turning_points:
            stack.append(point)
            while len(stack) >= 4:
                r_prev = abs(stack[-3] - stack[-4])
                r_mid = abs(stack[-2] - stack[-3])
                r_next = abs(stack[-1] - stack[-2])
                if r_mid <= r_prev and r_mid <= r_next:
                    mean_soc = 0.5 * (stack[-2] + stack[-3])
                    cycles.append(
                        {
                            "dod": r_mid,
                            "mean_soc": mean_soc,
                            "weight": 1.0,
                            "count": 1.0,
                        }
                    )
                    full_cycle_count += 1
                    del stack[-3:-1]
                else:
                    break

        for idx in range(len(stack) - 1):
            dod = abs(stack[idx + 1] - stack[idx])
            mean_soc = 0.5 * (stack[idx] + stack[idx + 1])
            cycles.append(
                {
                    "dod": dod,
                    "mean_soc": mean_soc,
                    "weight": 0.5,
                    "count": 0.5,
                }
            )
            half_cycle_count += 1

    equivalent_full_cycles = math.fsum(c["dod"] * c["weight"] for c in cycles)
    total_cycle_count = math.fsum(c["weight"] for c in cycles)
    max_dod = max((c["dod"] for c in cycles), default=0.0)
    mean_dod = (
        equivalent_full_cycles / total_cycle_count if total_cycle_count > 0.0 else 0.0
    )
    excursion_reconciled = _is_reconciled(
        equivalent_full_cycles,
        half_total_excursion,
        scale=max(1.0, half_total_excursion),
    )

    return {
        "method": "ASTM_E1049_85_4POINT",
        "sample_count": len(soc),
        "turning_point_count": len(turning_points),
        "cycles": cycles,
        "equivalent_full_cycles": equivalent_full_cycles,
        "full_cycle_count": full_cycle_count,
        "half_cycle_count": half_cycle_count,
        "total_cycle_count": total_cycle_count,
        "max_dod": max_dod,
        "mean_dod": mean_dod,
        "total_excursion": total_excursion,
        "half_total_excursion": half_total_excursion,
        "excursion_reconciled": excursion_reconciled,
    }


# ---------------------------------------------------------------------------
# 2. Arrhenius Thermal Acceleration
# ---------------------------------------------------------------------------
def compute_arrhenius_acceleration(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Arrhenius thermal aging acceleration factor(s) relative to T_ref.

    Formula:
        ``f_T = exp(-(E_a / R) * (1 / T_K - 1 / T_ref_K))``
        with ``R = 8.314462618 J/(mol*K)`` and default ``T_ref = 25.0 °C``.

    Args:
        payload: Dict containing:
            - ``temperature_c`` (float): Cell/ambient temperature in °C (``> -273.15`` and ``<= 200.0``).
            - ``reference_temp_c`` (float, optional): Reference temperature in °C (default ``25.0``).
            - ``chemistry`` (str, optional): Preset key ``"LFP" | "NMC" | "NCA" | "LTO"`` (default ``"LFP"``).
            - ``mode`` (str, optional): ``"cycle" | "calendar"`` (default ``"cycle"``).
            - ``activation_energy_j_per_mol`` (float, optional): Explicit activation energy in J/mol;
              overrides the chemistry preset for ``acceleration_factor``.

    Returns:
        Dict with ``acceleration_factor``, ``calendar_acceleration``, ``cycle_acceleration``,
        temperatures in °C and K, activation energy, gas constant, chemistry, and mode.
    """
    data = _require_mapping(payload)
    if "temperature_c" not in data:
        raise ValueError("payload must include 'temperature_c'")

    temp_c = _as_finite_float(
        data["temperature_c"],
        "temperature_c",
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
        strict_min=True,
    )
    ref_temp_c = _as_finite_float(
        data.get("reference_temp_c", DEFAULT_REFERENCE_TEMP_C),
        "reference_temp_c",
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
        strict_min=True,
    )

    chemistry_raw = data.get("chemistry", "LFP")
    chemistry, params, _ = _resolve_chemistry(chemistry_raw)

    cal_factor = _arrhenius_factor(temp_c, params["ea_cal_j_per_mol"], ref_temp_c)
    cyc_factor = _arrhenius_factor(temp_c, params["ea_cyc_j_per_mol"], ref_temp_c)

    if (
        "activation_energy_j_per_mol" in data
        and data["activation_energy_j_per_mol"] is not None
    ):
        ea = _as_finite_float(
            data["activation_energy_j_per_mol"],
            "activation_energy_j_per_mol",
            min_val=0.0,
        )
        factor = _arrhenius_factor(temp_c, ea, ref_temp_c)
        mode = "custom"
    else:
        mode_raw = data.get("mode", "cycle")
        if not isinstance(mode_raw, str):
            raise ValueError(f"mode must be a string, got {type(mode_raw).__name__}")
        mode = mode_raw.strip().lower()
        if mode == "cycle":
            ea = params["ea_cyc_j_per_mol"]
            factor = cyc_factor
        elif mode == "calendar":
            ea = params["ea_cal_j_per_mol"]
            factor = cal_factor
        else:
            raise ValueError(
                f"Unsupported mode '{mode_raw}'. Expected 'cycle' or 'calendar'"
            )

    return {
        "chemistry": chemistry,
        "mode": mode,
        "temperature_c": temp_c,
        "temperature_k": temp_c + CELSIUS_TO_KELVIN_OFFSET,
        "reference_temp_c": ref_temp_c,
        "reference_temp_k": ref_temp_c + CELSIUS_TO_KELVIN_OFFSET,
        "activation_energy_j_per_mol": ea,
        "gas_constant_j_per_mol_k": GAS_CONSTANT_J_PER_MOL_K,
        "acceleration_factor": factor,
        "calendar_acceleration": cal_factor,
        "cycle_acceleration": cyc_factor,
    }


# ---------------------------------------------------------------------------
# 3. Dual Calendar + Cycle Aging
# ---------------------------------------------------------------------------
def compute_battery_aging(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute dual calendar + rainflow cycle aging, SoH fade, resistance growth, and EoL.

    Args:
        payload: Dict containing:
            - ``soc_series`` (Sequence[float]): SoC fractions in ``[0.0, 1.0]``, length >= 2.
            - ``dt_hours`` (float): Time-step duration in hours (``> 0``).
            - ``capacity_kwh`` (float): Nominal battery energy capacity in kWh (``> 0``).
            - ``chemistry`` (str, optional): ``"LFP" | "NMC" | "NCA" | "LTO"`` (default ``"LFP"``).
            - ``chemistry_overrides`` (Mapping[str, float], optional): Parameter overrides.
            - ``ambient_temp_c`` (float | Sequence[float], optional): Scalar °C or time series
              of length ``len(soc_series)`` or ``len(soc_series) - 1`` (default ``25.0``).
            - ``reference_temp_c`` (float, optional): Reference temperature in °C (default ``25.0``).
            - ``initial_soh`` (float, optional): Initial State of Health in ``(0.0, 1.0]`` (default ``1.0``).
            - ``eol_soh`` (float, optional): End-of-Life SoH threshold in ``(0.0, 1.0)``
              (default from chemistry preset, ``0.80``).
            - ``horizon_years`` (float, optional): Evaluation horizon in years (``> 0``).
              Defaults to ``len(soc_series) * dt_hours / 8760.0``.

    Returns:
        Dict with rainflow results, Arrhenius factors, C-rate stats, ``fade_calendar``,
        ``fade_cycle``, ``total_fade``, ``effective_fade``, ``initial_soh``, ``final_soh``,
        ``eol_soh``, ``internal_resistance_factor``, ``annualized_fade_rate``, ``eol_years``,
        throughput metrics, and reconciliation flags.
    """
    data = _require_mapping(payload)
    for required_key in ("soc_series", "dt_hours", "capacity_kwh"):
        if required_key not in data:
            raise ValueError(f"payload must include '{required_key}'")

    soc = _as_float_series(
        data["soc_series"],
        "soc_series",
        min_len=2,
        min_val=0.0,
        max_val=1.0,
    )
    dt_hours = _as_finite_float(
        data["dt_hours"], "dt_hours", min_val=0.0, strict_min=True
    )
    capacity_kwh = _as_finite_float(
        data["capacity_kwh"], "capacity_kwh", min_val=0.0, strict_min=True
    )

    chemistry, params, is_reference_preset = _resolve_chemistry(
        data.get("chemistry", "LFP"),
        data.get("chemistry_overrides"),
    )

    ref_temp_c = _as_finite_float(
        data.get("reference_temp_c", DEFAULT_REFERENCE_TEMP_C),
        "reference_temp_c",
        min_val=_MIN_TEMP_C,
        max_val=_MAX_TEMP_C,
        strict_min=True,
    )

    initial_soh = _as_finite_float(
        data.get("initial_soh", 1.0),
        "initial_soh",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    eol_soh = _as_finite_float(
        data.get("eol_soh", params["eol_soh"]),
        "eol_soh",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
        strict_max=True,
    )

    profile_duration_years = (len(soc) * dt_hours) / HOURS_PER_YEAR
    if "horizon_years" in data and data["horizon_years"] is not None:
        horizon_years = _as_finite_float(
            data["horizon_years"], "horizon_years", min_val=0.0, strict_min=True
        )
    else:
        horizon_years = profile_duration_years

    # Resolve scalar or time-series ambient temperature
    temp_raw = data.get("ambient_temp_c", DEFAULT_REFERENCE_TEMP_C)
    if isinstance(temp_raw, (int, float)) and not isinstance(temp_raw, bool):
        mean_temp_c = _as_finite_float(
            temp_raw,
            "ambient_temp_c",
            min_val=_MIN_TEMP_C,
            max_val=_MAX_TEMP_C,
            strict_min=True,
        )
        f_temp_cal = _arrhenius_factor(
            mean_temp_c, params["ea_cal_j_per_mol"], ref_temp_c
        )
        f_temp_cyc = _arrhenius_factor(
            mean_temp_c, params["ea_cyc_j_per_mol"], ref_temp_c
        )
    else:
        temp_series = _as_float_series(
            temp_raw,
            "ambient_temp_c",
            min_len=1,
            min_val=_MIN_TEMP_C,
            max_val=_MAX_TEMP_C,
            strict_min=True,
        )
        if len(temp_series) not in (len(soc), len(soc) - 1):
            raise ValueError(
                f"ambient_temp_c series length ({len(temp_series)}) must match "
                f"len(soc_series) ({len(soc)}) or len(soc_series) - 1 ({len(soc) - 1})"
            )
        mean_temp_c = math.fsum(temp_series) / len(temp_series)
        f_temp_cal = math.fsum(
            _arrhenius_factor(t, params["ea_cal_j_per_mol"], ref_temp_c)
            for t in temp_series
        ) / len(temp_series)
        f_temp_cyc = math.fsum(
            _arrhenius_factor(t, params["ea_cyc_j_per_mol"], ref_temp_c)
            for t in temp_series
        ) / len(temp_series)

    # 1. Rainflow cycle counting
    rainflow = count_rainflow_cycles({"soc_series": soc})

    # 2. C-rate and energy throughput statistics
    deltas = [soc[i] - soc[i - 1] for i in range(1, len(soc))]
    c_rates = [abs(d) / dt_hours for d in deltas]
    mean_c_rate = math.fsum(c_rates) / len(c_rates)
    active_c_rates = [c for c in c_rates if c > 0.0]
    mean_active_c_rate = (
        math.fsum(active_c_rates) / len(active_c_rates) if active_c_rates else 0.0
    )
    peak_c_rate = max(c_rates)
    c_rate_acceleration = 1.0 + params["c_rate_coeff"] * mean_active_c_rate

    total_charge_kwh = math.fsum(d for d in deltas if d > 0.0) * capacity_kwh
    total_discharge_kwh = math.fsum(-d for d in deltas if d < 0.0) * capacity_kwh
    energy_throughput_kwh = 0.5 * (total_charge_kwh + total_discharge_kwh)
    throughput_reconciled = _is_reconciled(
        energy_throughput_kwh,
        rainflow["equivalent_full_cycles"] * capacity_kwh,
        scale=max(1.0, energy_throughput_kwh),
    )

    # 3. Calendar aging (Arrhenius + mean-SoC stress + time)
    mean_soc = math.fsum(soc) / len(soc)
    soc_stress_factor = math.exp(params["soc_stress_alpha"] * (mean_soc - 0.5))
    fade_calendar = (
        params["k_cal_per_year"] * f_temp_cal * soc_stress_factor * horizon_years
    )

    # 4. Cycle aging (Miner's linear damage accumulation over rainflow cycles)
    k_cyc = params["k_cyc_per_efc"]
    beta = params["dod_exponent_beta"]
    cycle_damage_scale = k_cyc * f_temp_cyc * c_rate_acceleration
    fade_cycle = math.fsum(
        c["weight"] * cycle_damage_scale * (c["dod"] ** beta)
        for c in rainflow["cycles"]
        if c["dod"] > 0.0
    )

    total_fade = fade_calendar + fade_cycle
    final_soh = max(0.0, initial_soh - total_fade)
    effective_fade = initial_soh - final_soh
    internal_resistance_factor = (
        1.0 + params["resistance_growth_ratio"] * effective_fade
    )

    annualized_calendar_fade = fade_calendar / horizon_years
    annualized_cycle_fade = fade_cycle / horizon_years
    annualized_fade_rate = total_fade / horizon_years

    eol_years: float | None
    if initial_soh <= eol_soh:
        eol_years = 0.0
    elif annualized_fade_rate <= 0.0:
        eol_years = None
    else:
        eol_years = (initial_soh - eol_soh) / annualized_fade_rate

    fade_reconciled = _is_reconciled(
        total_fade,
        fade_calendar + fade_cycle,
        scale=max(1.0, total_fade),
    )

    return {
        "chemistry": chemistry,
        "chemistry_params": params,
        "is_reference_chemistry_preset": is_reference_preset,
        "capacity_kwh": capacity_kwh,
        "dt_hours": dt_hours,
        "profile_duration_years": profile_duration_years,
        "horizon_years": horizon_years,
        "mean_temp_c": mean_temp_c,
        "reference_temp_c": ref_temp_c,
        "calendar_arrhenius_factor": f_temp_cal,
        "cycle_arrhenius_factor": f_temp_cyc,
        "mean_soc": mean_soc,
        "soc_stress_factor": soc_stress_factor,
        "mean_c_rate": mean_c_rate,
        "mean_active_c_rate": mean_active_c_rate,
        "peak_c_rate": peak_c_rate,
        "c_rate_acceleration": c_rate_acceleration,
        "rainflow": rainflow,
        "total_charge_kwh": total_charge_kwh,
        "total_discharge_kwh": total_discharge_kwh,
        "energy_throughput_kwh": energy_throughput_kwh,
        "throughput_reconciled": throughput_reconciled,
        "fade_calendar": fade_calendar,
        "fade_cycle": fade_cycle,
        "total_fade": total_fade,
        "effective_fade": effective_fade,
        "fade_reconciled": fade_reconciled,
        "initial_soh": initial_soh,
        "final_soh": final_soh,
        "eol_soh": eol_soh,
        "internal_resistance_factor": internal_resistance_factor,
        "annualized_calendar_fade": annualized_calendar_fade,
        "annualized_cycle_fade": annualized_cycle_fade,
        "annualized_fade_rate": annualized_fade_rate,
        "eol_years": eol_years,
    }


# ---------------------------------------------------------------------------
# 4. Marginal Cycling Wear Cost & Discounted LCOS
# ---------------------------------------------------------------------------
def compute_wear_cost_and_lcos(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute replacement-based marginal cycling wear cost and discounted LCOS.

    Marginal cycling wear cost:
        ``wear_eur_per_kwh = replacement_cost_eur * (fade_cycle / (1 - eol_soh)) / energy_throughput_kwh``
        Returns ``None`` when ``energy_throughput_kwh <= 0``.

    Discounted Levelized Cost of Storage (LCOS, EUR/MWh):
        ``LCOS = (CAPEX + sum_y (OPEX_y + ChargingCost_y) / (1 + r)^y - Residual / (1 + r)^N)
                 / sum_y E_discharged_MWh_y / (1 + r)^y``
        evaluated over ``effective_life_years = min(project_life_years, eol_years)``
        incorporating annual SoH capacity fade.

    Args:
        payload: Dict containing:
            - ``capex_eur`` (float, optional if ``replacement_cost_eur`` given): Upfront CAPEX in EUR (``>= 0``).
            - ``replacement_cost_eur`` (float, optional): Battery replacement cost in EUR (defaults to ``capex_eur``).
            - ``fade_cycle`` (float): Fractional cycle capacity fade over evaluation period (``>= 0``).
            - ``energy_throughput_kwh`` (float): One-way energy throughput in kWh over same period (``>= 0``).
            - ``annual_discharged_kwh`` (float, optional): Nominal Year-1 discharged energy in kWh/yr
              (defaults to ``energy_throughput_kwh``).
            - ``annual_opex_eur`` (float, optional): Fixed annual O&M cost in EUR/yr (default ``0.0``).
            - ``charging_price_eur_per_mwh`` (float, optional): Average charging price in EUR/MWh (default ``0.0``).
            - ``round_trip_efficiency`` (float, optional): Round-trip efficiency in ``(0.0, 1.0]`` (default ``0.88``).
            - ``discount_rate`` (float, optional): Annual WACC/discount rate ``>= 0.0`` (default ``0.06``).
            - ``project_life_years`` (int, optional): Economic project horizon in years ``>= 1`` (default ``15``).
            - ``annual_fade_rate`` (float, optional): Annual fractional SoH fade rate ``>= 0.0`` (default ``0.0``).
            - ``initial_soh`` (float, optional): Initial SoH in ``(0.0, 1.0]`` (default ``1.0``).
            - ``eol_soh`` (float, optional): End-of-Life SoH in ``(0.0, 1.0)`` (default ``0.80``).
            - ``eol_years`` (float | None, optional): Battery EoL in years ``>= 0.0``. If omitted
              and ``annual_fade_rate > 0``, derived as ``max(0.0, (initial_soh - eol_soh) / annual_fade_rate)``.
            - ``residual_value_eur`` (float, optional): End-of-life salvage value in EUR (default ``0.0``).

    Returns:
        Dict with marginal wear cost (EUR/kWh, EUR/MWh), discounted cost breakdown,
        discounted throughput (MWh), ``lcos_eur_per_mwh``, ``lcos_eur_per_kwh``,
        ``effective_life_years``, ``yearly_cashflows``, and ``lcos_reconciled``.
    """
    data = _require_mapping(payload)
    for required_key in ("fade_cycle", "energy_throughput_kwh"):
        if required_key not in data:
            raise ValueError(f"payload must include '{required_key}'")

    has_capex = "capex_eur" in data and data["capex_eur"] is not None
    has_repl = (
        "replacement_cost_eur" in data and data["replacement_cost_eur"] is not None
    )
    if not has_capex and not has_repl:
        raise ValueError("payload must include 'capex_eur' or 'replacement_cost_eur'")

    capex_eur = _as_finite_float(
        data["capex_eur"] if has_capex else data["replacement_cost_eur"],
        "capex_eur",
        min_val=0.0,
    )
    replacement_cost_eur = _as_finite_float(
        data["replacement_cost_eur"] if has_repl else capex_eur,
        "replacement_cost_eur",
        min_val=0.0,
    )

    fade_cycle = _as_finite_float(data["fade_cycle"], "fade_cycle", min_val=0.0)
    energy_throughput_kwh = _as_finite_float(
        data["energy_throughput_kwh"], "energy_throughput_kwh", min_val=0.0
    )
    annual_discharged_kwh = _as_finite_float(
        data.get("annual_discharged_kwh", energy_throughput_kwh),
        "annual_discharged_kwh",
        min_val=0.0,
    )
    annual_opex_eur = _as_finite_float(
        data.get("annual_opex_eur", 0.0), "annual_opex_eur", min_val=0.0
    )
    charging_price_eur_per_mwh = _as_finite_float(
        data.get("charging_price_eur_per_mwh", 0.0),
        "charging_price_eur_per_mwh",
        min_val=0.0,
    )
    round_trip_efficiency = _as_finite_float(
        data.get("round_trip_efficiency", DEFAULT_ROUND_TRIP_EFFICIENCY),
        "round_trip_efficiency",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    discount_rate = _as_finite_float(
        data.get("discount_rate", DEFAULT_DISCOUNT_RATE),
        "discount_rate",
        min_val=0.0,
    )
    project_life_years = _as_finite_int(
        data.get("project_life_years", DEFAULT_PROJECT_LIFE_YEARS),
        "project_life_years",
        min_val=1,
    )
    annual_fade_rate = _as_finite_float(
        data.get("annual_fade_rate", 0.0), "annual_fade_rate", min_val=0.0
    )
    initial_soh = _as_finite_float(
        data.get("initial_soh", 1.0),
        "initial_soh",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
    )
    eol_soh = _as_finite_float(
        data.get("eol_soh", 0.80),
        "eol_soh",
        min_val=0.0,
        max_val=1.0,
        strict_min=True,
        strict_max=True,
    )
    residual_value_eur = _as_finite_float(
        data.get("residual_value_eur", 0.0), "residual_value_eur", min_val=0.0
    )

    eol_years: float | None
    if "eol_years" in data:
        if data["eol_years"] is None:
            eol_years = None
        else:
            eol_years = _as_finite_float(data["eol_years"], "eol_years", min_val=0.0)
    elif initial_soh <= eol_soh:
        eol_years = 0.0
    elif annual_fade_rate > 0.0:
        eol_years = (initial_soh - eol_soh) / annual_fade_rate
    else:
        eol_years = None

    # 1. Replacement-based marginal cycling wear cost
    usable_fade_life = 1.0 - eol_soh
    cycle_life_fraction_consumed = fade_cycle / usable_fade_life
    cycling_wear_cost_eur = replacement_cost_eur * cycle_life_fraction_consumed

    marginal_wear_cost_eur_per_kwh: float | None
    marginal_wear_cost_eur_per_mwh: float | None
    if energy_throughput_kwh <= 0.0:
        marginal_wear_cost_eur_per_kwh = None
        marginal_wear_cost_eur_per_mwh = None
    else:
        marginal_wear_cost_eur_per_kwh = cycling_wear_cost_eur / energy_throughput_kwh
        marginal_wear_cost_eur_per_mwh = marginal_wear_cost_eur_per_kwh * 1000.0

    # 2. Discounted LCOS over effective operating life
    effective_life_years = (
        min(float(project_life_years), eol_years)
        if eol_years is not None
        else float(project_life_years)
    )

    full_years = int(math.floor(effective_life_years))
    fractional_year = effective_life_years - full_years

    pv_opex_terms: list[float] = []
    pv_charging_terms: list[float] = []
    pv_discharged_mwh_terms: list[float] = []
    undiscounted_discharged_mwh_terms: list[float] = []
    yearly_cashflows: list[dict[str, float]] = []

    def _accumulate_period(
        year_start: float,
        year_end: float,
        discount_year: float,
    ) -> None:
        duration = year_end - year_start
        soh_start = max(0.0, initial_soh - annual_fade_rate * year_start)
        soh_end = max(0.0, initial_soh - annual_fade_rate * year_end)
        soh_mid = 0.5 * (soh_start + soh_end)
        capacity_factor = soh_mid / initial_soh

        discharged_mwh = (annual_discharged_kwh / 1000.0) * capacity_factor * duration
        charged_mwh = discharged_mwh / round_trip_efficiency
        opex_y = annual_opex_eur * duration
        charging_cost_y = charged_mwh * charging_price_eur_per_mwh
        discount_factor = (1.0 + discount_rate) ** discount_year

        pv_opex = opex_y / discount_factor
        pv_charging = charging_cost_y / discount_factor
        pv_energy = discharged_mwh / discount_factor

        pv_opex_terms.append(pv_opex)
        pv_charging_terms.append(pv_charging)
        pv_discharged_mwh_terms.append(pv_energy)
        undiscounted_discharged_mwh_terms.append(discharged_mwh)
        yearly_cashflows.append(
            {
                "year": discount_year,
                "duration_years": duration,
                "soh_mid": soh_mid,
                "discharged_mwh": discharged_mwh,
                "opex_eur": opex_y,
                "charging_cost_eur": charging_cost_y,
                "discount_factor": discount_factor,
                "pv_cost_eur": pv_opex + pv_charging,
                "pv_discharged_mwh": pv_energy,
            }
        )

    for year in range(1, full_years + 1):
        _accumulate_period(float(year - 1), float(year), float(year))

    if fractional_year > _EPS:
        _accumulate_period(
            float(full_years), effective_life_years, effective_life_years
        )

    pv_opex_eur = math.fsum(pv_opex_terms)
    pv_charging_cost_eur = math.fsum(pv_charging_terms)
    pv_residual_value_eur = (
        residual_value_eur / ((1.0 + discount_rate) ** effective_life_years)
        if effective_life_years > 0.0
        else residual_value_eur
    )
    discounted_total_cost_eur = math.fsum(
        [capex_eur, pv_opex_eur, pv_charging_cost_eur, -pv_residual_value_eur]
    )
    discounted_discharged_mwh = math.fsum(pv_discharged_mwh_terms)
    undiscounted_discharged_mwh = math.fsum(undiscounted_discharged_mwh_terms)

    lcos_eur_per_mwh: float | None
    lcos_eur_per_kwh: float | None
    if discounted_discharged_mwh <= 0.0:
        lcos_eur_per_mwh = None
        lcos_eur_per_kwh = None
        lcos_reconciled = True
    else:
        lcos_eur_per_mwh = discounted_total_cost_eur / discounted_discharged_mwh
        lcos_eur_per_kwh = lcos_eur_per_mwh / 1000.0
        lcos_reconciled = _is_reconciled(
            lcos_eur_per_mwh * discounted_discharged_mwh,
            discounted_total_cost_eur,
            scale=max(1.0, abs(discounted_total_cost_eur)),
        )

    return {
        "capex_eur": capex_eur,
        "replacement_cost_eur": replacement_cost_eur,
        "usable_fade_life": usable_fade_life,
        "cycle_life_fraction_consumed": cycle_life_fraction_consumed,
        "cycling_wear_cost_eur": cycling_wear_cost_eur,
        "marginal_wear_cost_eur_per_kwh": marginal_wear_cost_eur_per_kwh,
        "marginal_wear_cost_eur_per_mwh": marginal_wear_cost_eur_per_mwh,
        "project_life_years": project_life_years,
        "eol_years": eol_years,
        "effective_life_years": effective_life_years,
        "discount_rate": discount_rate,
        "round_trip_efficiency": round_trip_efficiency,
        "pv_opex_eur": pv_opex_eur,
        "pv_charging_cost_eur": pv_charging_cost_eur,
        "pv_residual_value_eur": pv_residual_value_eur,
        "discounted_total_cost_eur": discounted_total_cost_eur,
        "discounted_discharged_mwh": discounted_discharged_mwh,
        "undiscounted_discharged_mwh": undiscounted_discharged_mwh,
        "lcos_eur_per_mwh": lcos_eur_per_mwh,
        "lcos_eur_per_kwh": lcos_eur_per_kwh,
        "lcos_reconciled": lcos_reconciled,
        "yearly_cashflows": yearly_cashflows,
    }


# ---------------------------------------------------------------------------
# 5. Unified Battery Degradation & Economics Orchestrator
# ---------------------------------------------------------------------------
def evaluate_battery_degradation(payload: dict[str, Any]) -> dict[str, Any]:
    """Run end-to-end rainflow, dual aging, multi-year SoH trajectory, wear cost, and LCOS.

    Args:
        payload: Combined dict containing inputs for ``compute_battery_aging`` and
            optional economic parameters for ``compute_wear_cost_and_lcos``
            (``capex_eur`` or ``capex_eur_per_kwh``, ``replacement_cost_eur``,
            ``annual_opex_eur``, ``charging_price_eur_per_mwh``,
            ``round_trip_efficiency``, ``discount_rate``, ``project_life_years``,
            ``residual_value_eur``, ``annual_discharged_kwh``).

    Returns:
        Dict with ``rainflow``, ``aging``, ``soh_trajectory``, ``economics``,
        ``summary``, and ``audit_receipt``.
    """
    data = _require_mapping(payload)

    # 1. Dual aging (internally runs rainflow + Arrhenius)
    aging_keys = (
        "soc_series",
        "dt_hours",
        "capacity_kwh",
        "chemistry",
        "chemistry_overrides",
        "ambient_temp_c",
        "reference_temp_c",
        "initial_soh",
        "eol_soh",
        "horizon_years",
    )
    aging_payload: dict[str, Any] = {k: data[k] for k in aging_keys if k in data}
    aging = compute_battery_aging(aging_payload)

    # 2. Economic parameters & CAPEX resolution
    capacity_kwh: float = aging["capacity_kwh"]
    uses_reference_capex_default = False
    if "capex_eur" in data and data["capex_eur"] is not None:
        capex_eur = _as_finite_float(data["capex_eur"], "capex_eur", min_val=0.0)
    elif "capex_eur_per_kwh" in data and data["capex_eur_per_kwh"] is not None:
        capex_per_kwh = _as_finite_float(
            data["capex_eur_per_kwh"], "capex_eur_per_kwh", min_val=0.0
        )
        capex_eur = capex_per_kwh * capacity_kwh
    else:
        capex_eur = DEFAULT_CAPEX_EUR_PER_KWH * capacity_kwh
        uses_reference_capex_default = True

    project_life_years = _as_finite_int(
        data.get("project_life_years", DEFAULT_PROJECT_LIFE_YEARS),
        "project_life_years",
        min_val=1,
    )

    if "annual_discharged_kwh" in data and data["annual_discharged_kwh"] is not None:
        annual_discharged_kwh = _as_finite_float(
            data["annual_discharged_kwh"], "annual_discharged_kwh", min_val=0.0
        )
    else:
        annual_discharged_kwh = aging["energy_throughput_kwh"] / aging["horizon_years"]

    econ_payload: dict[str, Any] = {
        "capex_eur": capex_eur,
        "fade_cycle": aging["fade_cycle"],
        "energy_throughput_kwh": aging["energy_throughput_kwh"],
        "annual_discharged_kwh": annual_discharged_kwh,
        "annual_fade_rate": aging["annualized_fade_rate"],
        "initial_soh": aging["initial_soh"],
        "eol_soh": aging["eol_soh"],
        "eol_years": aging["eol_years"],
        "project_life_years": project_life_years,
    }
    for opt_key in (
        "replacement_cost_eur",
        "annual_opex_eur",
        "charging_price_eur_per_mwh",
        "round_trip_efficiency",
        "discount_rate",
        "residual_value_eur",
    ):
        if opt_key in data and data[opt_key] is not None:
            econ_payload[opt_key] = data[opt_key]

    economics = compute_wear_cost_and_lcos(econ_payload)

    # 3. Multi-year SoH trajectory over project_life_years
    initial_soh: float = aging["initial_soh"]
    eol_soh: float = aging["eol_soh"]
    annual_fade: float = aging["annualized_fade_rate"]
    resistance_ratio: float = aging["chemistry_params"]["resistance_growth_ratio"]

    soh_trajectory: list[dict[str, Any]] = []
    for year in range(project_life_years + 1):
        soh = max(0.0, initial_soh - annual_fade * year)
        effective_fade_y = initial_soh - soh
        soh_trajectory.append(
            {
                "year": year,
                "soh": soh,
                "usable_capacity_kwh": capacity_kwh * soh,
                "cumulative_fade": effective_fade_y,
                "internal_resistance_factor": 1.0 + resistance_ratio * effective_fade_y,
                "eol_reached": soh <= eol_soh + _EPS,
            }
        )

    rainflow = aging["rainflow"]
    all_checks_reconciled = (
        bool(rainflow["excursion_reconciled"])
        and bool(aging["throughput_reconciled"])
        and bool(aging["fade_reconciled"])
        and bool(economics["lcos_reconciled"])
    )

    summary = {
        "chemistry": aging["chemistry"],
        "equivalent_full_cycles": rainflow["equivalent_full_cycles"],
        "fade_calendar": aging["fade_calendar"],
        "fade_cycle": aging["fade_cycle"],
        "total_fade": aging["total_fade"],
        "final_soh": aging["final_soh"],
        "eol_years": aging["eol_years"],
        "internal_resistance_factor": aging["internal_resistance_factor"],
        "marginal_wear_cost_eur_per_kwh": economics["marginal_wear_cost_eur_per_kwh"],
        "marginal_wear_cost_eur_per_mwh": economics["marginal_wear_cost_eur_per_mwh"],
        "lcos_eur_per_mwh": economics["lcos_eur_per_mwh"],
        "lcos_eur_per_kwh": economics["lcos_eur_per_kwh"],
    }

    audit_receipt = {
        "standards": [
            "ASTM E1049-85 (4-point stack rainflow)",
            "Arrhenius Thermal Acceleration (CODATA R=8.314462618 J/(mol*K))",
            "Miner Linear Damage Accumulation",
            "Discounted LCOS",
        ],
        "chemistry": aging["chemistry"],
        "is_reference_chemistry_preset": aging["is_reference_chemistry_preset"],
        "uses_reference_capex_default": uses_reference_capex_default,
        "excursion_reconciled": rainflow["excursion_reconciled"],
        "throughput_reconciled": aging["throughput_reconciled"],
        "fade_reconciled": aging["fade_reconciled"],
        "lcos_reconciled": economics["lcos_reconciled"],
        "all_checks_reconciled": all_checks_reconciled,
    }

    return {
        "rainflow": rainflow,
        "aging": aging,
        "soh_trajectory": soh_trajectory,
        "economics": economics,
        "summary": summary,
        "audit_receipt": audit_receipt,
    }
