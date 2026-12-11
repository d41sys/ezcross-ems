"""ISO/IEC 30134 data center flexibility, deferrable compute, waste-heat recovery & N+1 UPS engine.

Pure stdlib calculation module providing side-effect-free functions for:
- ISO/IEC 30134 facility KPIs (PUE, REF, ERF, CUE, WUE) with ambient-temperature-dependent
  free-cooling/chiller COP, direct-to-chip liquid vs air-cooled waste-heat recovery,
  optional Carnot/Lorentz heat-pump lift to district heating supply temperature, and
  exact First-Law thermal & electrical conservation checks.
- Deferrable compute workload shifting under strict SLA release/deadline windows and
  aggregate IT rack ceilings, minimizing effective marginal electricity, carbon, and
  cooling-PUE cost.
- N+1 UPS lithium-ion battery peak shaving and price/carbon/PV arbitrage strictly
  honoring mandatory outage-backup autonomy energy reserves and exact battery energy
  conservation.
- Baseline vs flexible operation comparative evaluation across arbitrary horizons
  (24h, 8,760h hourly, 35,040 15-min steps).

ISO/IEC 30134-6 ERF note:
    ``erf`` is computed using the canonical ISO/IEC 30134-6 definition
    ``q_reused_dh_kwh / e_total_kwh``. Without heat-pump boost, ``q_reused_dh_kwh ==
    q_waste_captured_kwh <= e_it_kwh <= e_total_kwh``, so ``erf`` lies in ``[0, 1]``.
    When an on-site heat pump boosts captured waste heat from ``t_capture_c`` to
    ``t_dh_supply_c``, ``q_reused_dh_kwh = q_waste_captured_kwh + q_hp_boost_elec_kwh``
    while ``q_hp_boost_elec_kwh`` is included in ``e_total_kwh``; under high capture
    fraction and high heat-pump COP, ``erf`` may approach or exceed ``1.0``. The
    companion metric ``erf_capture_only = q_waste_captured_kwh / e_total_kwh`` is
    always bounded in ``[0, 1]``.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical constants & defaults
# ---------------------------------------------------------------------------
_ABSOLUTE_ZERO_C: float = -273.15
_KELVIN_OFFSET: float = 273.15

_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_ETA_UPS_PATH: float = 0.94
_DEFAULT_AUX_LOAD_KW: float = 0.0
_DEFAULT_COP_MIN: float = 1.5
_DEFAULT_CHILLER_TEMP_DEGRADATION_PER_C: float = 0.025
_DEFAULT_T_DH_SUPPLY_C: float = 65.0
_DEFAULT_HP_CARNOT_EFFICIENCY: float = 0.50
_DEFAULT_HP_COP_MIN: float = 1.5
_DEFAULT_HP_COP_MAX: float = 10.0
_DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH: float = 0.35
_DEFAULT_GRID_RENEWABLE_SHARE: float = 0.0
_DEFAULT_UPS_ETA_CHARGE: float = 0.95
_DEFAULT_UPS_ETA_DISCHARGE: float = 0.95
_DEFAULT_UPS_SOC_MIN_FRACTION: float = 0.10
_DEFAULT_UPS_SOC_MAX_FRACTION: float = 0.95
_DEFAULT_UPS_AUTONOMY_MINUTES: float = 15.0

_COOLING_PRESETS: dict[str, dict[str, float]] = {
    "air": {
        "t_free_cooling_c": 12.0,
        "t_mechanical_c": 24.0,
        "cop_free_cooling": 12.0,
        "cop_mechanical": 4.0,
        "capture_fraction": 0.50,
        "t_capture_c": 35.0,
        "water_intensity_l_per_kwh_rejected": 0.40,
    },
    "liquid": {
        "t_free_cooling_c": 25.0,
        "t_mechanical_c": 38.0,
        "cop_free_cooling": 18.0,
        "cop_mechanical": 5.5,
        "capture_fraction": 0.80,
        "t_capture_c": 60.0,
        "water_intensity_l_per_kwh_rejected": 0.15,
    },
}

_COOLING_ALIASES: dict[str, str] = {
    "air": "air",
    "liquid": "liquid",
    "direct_to_chip": "liquid",
}


# ---------------------------------------------------------------------------
# Numeric precision & input boundary validation helpers
# ---------------------------------------------------------------------------
def _is_close(a: float, b: float, scale: float | None = None) -> bool:
    """Magnitude-scaled floating-point comparison."""
    ref = max(abs(a), abs(b)) if scale is None else abs(scale)
    abs_tol = max(1e-12, 1e-9 * ref)
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=abs_tol)


def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict.")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool.")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an int (not bool).")
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}, got {value}.")
    if max_value is not None and value > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}, got {value}.")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number (not bool).")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite, got {value!r}.")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"'{name}' must be > {min_value}, got {result}.")
        if not strict_min and result < min_value:
            raise ValueError(f"'{name}' must be >= {min_value}, got {result}.")
    if max_value is not None:
        if strict_max and result >= max_value:
            raise ValueError(f"'{name}' must be < {max_value}, got {result}.")
        if not strict_max and result > max_value:
            raise ValueError(f"'{name}' must be <= {max_value}, got {result}.")
    return result


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_empty: bool = False,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes, dict)) or not isinstance(value, Sequence):
        raise ValueError(f"'{name}' must be a sequence of finite numbers.")
    length = len(value)
    if not allow_empty and length == 0:
        raise ValueError(f"'{name}' must not be empty.")
    if expected_len is not None and length != expected_len:
        raise ValueError(
            f"'{name}' length ({length}) must match horizon length ({expected_len})."
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
            )
        )
    return out


def _resolve_scalar_or_series(
    value: Any,
    name: str,
    horizon: int,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be a finite number or sequence (not bool).")
    if isinstance(value, (int, float)):
        scalar = _require_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
        )
        return [scalar] * horizon
    return _require_float_sequence(
        value,
        name,
        expected_len=horizon,
        min_value=min_value,
        max_value=max_value,
    )


# ---------------------------------------------------------------------------
# Cooling & waste-heat physics helpers
# ---------------------------------------------------------------------------
def _parse_cooling_and_thermal_config(params: dict[str, Any]) -> dict[str, Any]:
    raw_cooling_type = params.get("cooling_type", "air")
    if (
        not isinstance(raw_cooling_type, str)
        or raw_cooling_type not in _COOLING_ALIASES
    ):
        valid = ", ".join(sorted(_COOLING_ALIASES))
        raise ValueError(
            f"'cooling_type' must be one of ({valid}), got {raw_cooling_type!r}."
        )
    cooling_type = _COOLING_ALIASES[raw_cooling_type]
    preset = _COOLING_PRESETS[cooling_type]

    dt_hours = _require_finite_float(
        params.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        min_value=0.0,
        strict_min=True,
    )
    t_free_cooling_c = _require_finite_float(
        params.get("t_free_cooling_c", preset["t_free_cooling_c"]),
        "t_free_cooling_c",
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )
    t_mechanical_c = _require_finite_float(
        params.get("t_mechanical_c", preset["t_mechanical_c"]),
        "t_mechanical_c",
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )
    if t_free_cooling_c >= t_mechanical_c:
        raise ValueError(
            f"'t_free_cooling_c' ({t_free_cooling_c}) must be strictly less than "
            f"'t_mechanical_c' ({t_mechanical_c})."
        )

    cop_free_cooling = _require_finite_float(
        params.get("cop_free_cooling", preset["cop_free_cooling"]),
        "cop_free_cooling",
        min_value=0.0,
        strict_min=True,
    )
    cop_mechanical = _require_finite_float(
        params.get("cop_mechanical", preset["cop_mechanical"]),
        "cop_mechanical",
        min_value=0.0,
        strict_min=True,
    )
    if cop_free_cooling < cop_mechanical:
        raise ValueError(
            f"'cop_free_cooling' ({cop_free_cooling}) must be >= "
            f"'cop_mechanical' ({cop_mechanical})."
        )
    cop_min = _require_finite_float(
        params.get("cop_min", _DEFAULT_COP_MIN),
        "cop_min",
        min_value=0.0,
        strict_min=True,
    )
    if cop_min > cop_mechanical:
        raise ValueError(
            f"'cop_min' ({cop_min}) must be <= 'cop_mechanical' ({cop_mechanical})."
        )
    chiller_deg = _require_finite_float(
        params.get(
            "chiller_temp_degradation_per_c",
            _DEFAULT_CHILLER_TEMP_DEGRADATION_PER_C,
        ),
        "chiller_temp_degradation_per_c",
        min_value=0.0,
    )
    eta_ups_path = _require_finite_float(
        params.get("eta_ups_path", _DEFAULT_ETA_UPS_PATH),
        "eta_ups_path",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    aux_load_kw = _require_finite_float(
        params.get("aux_load_kw", _DEFAULT_AUX_LOAD_KW),
        "aux_load_kw",
        min_value=0.0,
    )

    enable_whr = _require_bool(
        params.get("enable_waste_heat_recovery", True),
        "enable_waste_heat_recovery",
    )
    capture_fraction = _require_finite_float(
        params.get("capture_fraction", preset["capture_fraction"]),
        "capture_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    if not enable_whr:
        effective_capture_fraction = 0.0
    else:
        effective_capture_fraction = capture_fraction

    t_capture_c = _require_finite_float(
        params.get("t_capture_c", preset["t_capture_c"]),
        "t_capture_c",
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )
    t_dh_supply_c = _require_finite_float(
        params.get("t_dh_supply_c", _DEFAULT_T_DH_SUPPLY_C),
        "t_dh_supply_c",
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )
    hp_carnot_eff = _require_finite_float(
        params.get("hp_carnot_efficiency", _DEFAULT_HP_CARNOT_EFFICIENCY),
        "hp_carnot_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    hp_cop_min = _require_finite_float(
        params.get("hp_cop_min", _DEFAULT_HP_COP_MIN),
        "hp_cop_min",
        min_value=1.0,
        strict_min=True,
    )
    hp_cop_max = _require_finite_float(
        params.get("hp_cop_max", _DEFAULT_HP_COP_MAX),
        "hp_cop_max",
        min_value=hp_cop_min,
    )
    raw_hp_override = params.get("hp_cop_override")
    hp_cop_override: float | None = None
    if raw_hp_override is not None:
        hp_cop_override = _require_finite_float(
            raw_hp_override,
            "hp_cop_override",
            min_value=1.0,
            strict_min=True,
        )

    grid_renewable_share = _require_finite_float(
        params.get("grid_renewable_share", _DEFAULT_GRID_RENEWABLE_SHARE),
        "grid_renewable_share",
        min_value=0.0,
        max_value=1.0,
    )
    water_intensity = _require_finite_float(
        params.get(
            "water_intensity_l_per_kwh_rejected",
            preset["water_intensity_l_per_kwh_rejected"],
        ),
        "water_intensity_l_per_kwh_rejected",
        min_value=0.0,
    )

    hp_boost_active = effective_capture_fraction > 0.0 and t_dh_supply_c > t_capture_c
    hp_cop: float | None = None
    if hp_boost_active:
        if hp_cop_override is not None:
            hp_cop = hp_cop_override
        else:
            delta_t = t_dh_supply_c - t_capture_c
            t_dh_k = t_dh_supply_c + _KELVIN_OFFSET
            cop_carnot = t_dh_k / delta_t
            cop_raw = hp_carnot_eff * cop_carnot
            hp_cop = max(hp_cop_min, min(hp_cop_max, cop_raw))

    return {
        "cooling_type": cooling_type,
        "dt_hours": dt_hours,
        "t_free_cooling_c": t_free_cooling_c,
        "t_mechanical_c": t_mechanical_c,
        "cop_free_cooling": cop_free_cooling,
        "cop_mechanical": cop_mechanical,
        "cop_min": cop_min,
        "chiller_temp_degradation_per_c": chiller_deg,
        "eta_ups_path": eta_ups_path,
        "aux_load_kw": aux_load_kw,
        "enable_waste_heat_recovery": enable_whr,
        "capture_fraction": effective_capture_fraction,
        "t_capture_c": t_capture_c,
        "t_dh_supply_c": t_dh_supply_c,
        "hp_boost_active": hp_boost_active,
        "hp_cop": hp_cop,
        "grid_renewable_share": grid_renewable_share,
        "water_intensity_l_per_kwh_rejected": water_intensity,
    }


def _compute_ambient_cooling_cop(
    t_amb_c: float,
    *,
    t_free_cooling_c: float,
    t_mechanical_c: float,
    cop_free_cooling: float,
    cop_mechanical: float,
    cop_min: float,
    chiller_deg: float,
) -> float:
    """Compute ambient-temperature-dependent cooling COP (monotonically non-increasing)."""
    if t_amb_c <= t_free_cooling_c:
        return cop_free_cooling
    if t_amb_c < t_mechanical_c:
        alpha = (t_amb_c - t_free_cooling_c) / (t_mechanical_c - t_free_cooling_c)
        inv_cop = (1.0 - alpha) / cop_free_cooling + alpha / cop_mechanical
        return 1.0 / inv_cop
    excess_c = t_amb_c - t_mechanical_c
    degraded = cop_mechanical / (1.0 + chiller_deg * excess_c)
    return max(cop_min, degraded)


# ---------------------------------------------------------------------------
# Public API 1: ISO/IEC 30134 Facility KPIs & Cooling/Waste-Heat Physics
# ---------------------------------------------------------------------------
def compute_datacenter_kpis(params: dict[str, Any]) -> dict[str, Any]:
    """Compute ISO/IEC 30134 facility KPIs and thermal/electrical energy balances.

    Args:
        params: Input configuration dictionary containing:
            - ``it_load_kw`` (Sequence[float]): IT electrical load series in kW (>= 0).
            - ``ambient_temp_c`` (Sequence[float]): Outdoor dry-bulb temperature in °C.
            - ``dt_hours`` (float, optional): Timestep length in hours (default 1.0).
            - ``cooling_type`` (str, optional): ``"air"``, ``"liquid"``, or
              ``"direct_to_chip"`` (default ``"air"``).
            - ``t_free_cooling_c``, ``t_mechanical_c`` (float, optional): Economizer
              and mechanical chiller temperature thresholds in °C.
            - ``cop_free_cooling``, ``cop_mechanical``, ``cop_min`` (float, optional):
              Cooling COP parameters (dimensionless).
            - ``chiller_temp_degradation_per_c`` (float, optional): Chiller COP
              degradation rate per °C above ``t_mechanical_c`` (default 0.025).
            - ``eta_ups_path`` (float, optional): UPS/PDU electrical distribution path
              efficiency in (0, 1] (default 0.94).
            - ``aux_load_kw`` (float, optional): Constant auxiliary load in kW.
            - ``enable_waste_heat_recovery`` (bool, optional): Enable district heating
              waste-heat capture (default True).
            - ``capture_fraction`` (float, optional): Captured IT heat fraction [0, 1].
            - ``t_capture_c`` (float, optional): Waste-heat capture temperature in °C.
            - ``t_dh_supply_c`` (float, optional): District heating supply temp in °C.
            - ``hp_carnot_efficiency`` (float, optional): Heat-pump Carnot/Lorentz
              efficiency in (0, 1] (default 0.50).
            - ``hp_cop_min``, ``hp_cop_max``, ``hp_cop_override`` (float, optional):
              Heat-pump COP bounds/override (> 1.0).
            - ``dh_demand_kw`` (Sequence[float], optional): District heating thermal
              demand ceiling in kW_th.
            - ``renewable_kw`` (Sequence[float], optional): Onsite renewable generation
              in kW.
            - ``grid_renewable_share`` (float, optional): Certified renewable share of
              net grid imports in [0, 1].
            - ``grid_emission_factor_kg_per_kwh`` (float | Sequence[float], optional):
              Grid CO2 intensity in kg CO2/kWh.
            - ``water_intensity_l_per_kwh_rejected`` (float, optional): Cooling makeup
              water intensity in L/kWh of rejected waste heat.
            - ``ups_charge_kw``, ``ups_discharge_kw`` (Sequence[float], optional):
              AC-side UPS battery charge/discharge power series in kW.
            - ``ups_eta_charge``, ``ups_eta_discharge`` (float, optional): UPS battery
              charge/discharge efficiencies in (0, 1].

    Returns:
        Dictionary of ISO/IEC 30134 KPIs (``pue``, ``ref``, ``erf``, ``cue_kg_per_kwh``,
        ``wue_l_per_kwh``), energy and thermal balance breakdowns, cooling/HP
        diagnostics, reconciliation booleans, and per-step series.
    """
    cfg_in = _require_dict(params, "params")
    if "it_load_kw" not in cfg_in:
        raise ValueError("'it_load_kw' is required.")
    if "ambient_temp_c" not in cfg_in:
        raise ValueError("'ambient_temp_c' is required.")

    it_load_kw = _require_float_sequence(
        cfg_in["it_load_kw"], "it_load_kw", min_value=0.0
    )
    horizon = len(it_load_kw)
    ambient_temp_c = _require_float_sequence(
        cfg_in["ambient_temp_c"],
        "ambient_temp_c",
        expected_len=horizon,
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )

    cfg = _parse_cooling_and_thermal_config(cfg_in)
    dt_hours: float = cfg["dt_hours"]

    e_it_kwh = math.fsum(it_load_kw) * dt_hours
    if e_it_kwh <= 0.0:
        raise ValueError(
            "Total IT energy must be strictly positive to compute ISO/IEC 30134 KPIs."
        )

    dh_demand_kw: list[float] | None = None
    if cfg_in.get("dh_demand_kw") is not None:
        dh_demand_kw = _require_float_sequence(
            cfg_in["dh_demand_kw"],
            "dh_demand_kw",
            expected_len=horizon,
            min_value=0.0,
        )

    renewable_kw: list[float] = (
        [0.0] * horizon
        if cfg_in.get("renewable_kw") is None
        else _require_float_sequence(
            cfg_in["renewable_kw"],
            "renewable_kw",
            expected_len=horizon,
            min_value=0.0,
        )
    )
    grid_ef_series = _resolve_scalar_or_series(
        cfg_in.get(
            "grid_emission_factor_kg_per_kwh",
            _DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH,
        ),
        "grid_emission_factor_kg_per_kwh",
        horizon,
        min_value=0.0,
    )

    ups_charge_kw: list[float] = (
        [0.0] * horizon
        if cfg_in.get("ups_charge_kw") is None
        else _require_float_sequence(
            cfg_in["ups_charge_kw"],
            "ups_charge_kw",
            expected_len=horizon,
            min_value=0.0,
        )
    )
    ups_discharge_kw: list[float] = (
        [0.0] * horizon
        if cfg_in.get("ups_discharge_kw") is None
        else _require_float_sequence(
            cfg_in["ups_discharge_kw"],
            "ups_discharge_kw",
            expected_len=horizon,
            min_value=0.0,
        )
    )
    ups_eta_chg = _require_finite_float(
        cfg_in.get("ups_eta_charge", _DEFAULT_UPS_ETA_CHARGE),
        "ups_eta_charge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    ups_eta_dis = _require_finite_float(
        cfg_in.get("ups_eta_discharge", _DEFAULT_UPS_ETA_DISCHARGE),
        "ups_eta_discharge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    t_free_c: float = cfg["t_free_cooling_c"]
    t_mech_c: float = cfg["t_mechanical_c"]
    cop_free: float = cfg["cop_free_cooling"]
    cop_mech: float = cfg["cop_mechanical"]
    cop_min: float = cfg["cop_min"]
    chiller_deg: float = cfg["chiller_temp_degradation_per_c"]
    eta_ups_path: float = cfg["eta_ups_path"]
    aux_load_kw: float = cfg["aux_load_kw"]
    capture_fraction: float = cfg["capture_fraction"]
    hp_boost_active: bool = cfg["hp_boost_active"]
    hp_cop: float | None = cfg["hp_cop"]
    grid_ren_share: float = cfg["grid_renewable_share"]
    water_intensity: float = cfg["water_intensity_l_per_kwh_rejected"]

    elec_loss_factor = (1.0 / eta_ups_path) - 1.0
    hp_elec_per_kw_captured = (
        (1.0 / (hp_cop - 1.0)) if (hp_boost_active and hp_cop is not None) else 0.0
    )
    dh_out_per_kw_captured = 1.0 + hp_elec_per_kw_captured

    cop_series: list[float] = []
    pue_marginal_series: list[float] = []
    p_cooling_series: list[float] = []
    p_elec_loss_series: list[float] = []
    p_hp_boost_series: list[float] = []
    p_dc_load_series: list[float] = []
    q_captured_series: list[float] = []
    q_rejected_series: list[float] = []
    q_reused_dh_series: list[float] = []
    e_meter_steps: list[float] = []
    e_onsite_ren_steps: list[float] = []
    e_grid_import_steps: list[float] = []
    co2_steps: list[float] = []
    water_steps: list[float] = []

    for idx in range(horizon):
        p_it = it_load_kw[idx]
        t_amb = ambient_temp_c[idx]
        cop = _compute_ambient_cooling_cop(
            t_amb,
            t_free_cooling_c=t_free_c,
            t_mechanical_c=t_mech_c,
            cop_free_cooling=cop_free,
            cop_mechanical=cop_mech,
            cop_min=cop_min,
            chiller_deg=chiller_deg,
        )
        p_cool = p_it / cop
        p_el_loss = p_it * elec_loss_factor

        q_cap_potential = capture_fraction * p_it
        q_dh_potential = q_cap_potential * dh_out_per_kw_captured
        if dh_demand_kw is not None and q_dh_potential > dh_demand_kw[idx]:
            q_dh = dh_demand_kw[idx]
            q_cap = q_dh / dh_out_per_kw_captured
        else:
            q_dh = q_dh_potential
            q_cap = q_cap_potential

        p_hp = q_cap * hp_elec_per_kw_captured
        q_rej = p_it - q_cap
        if q_rej < 0.0 and q_rej > -1e-12:
            q_rej = 0.0

        p_dc_load = p_it + p_cool + p_el_loss + aux_load_kw + p_hp
        p_meter = p_dc_load + ups_charge_kw[idx] - ups_discharge_kw[idx]
        if p_meter < -1e-9:
            raise ValueError(
                f"UPS discharge ({ups_discharge_kw[idx]} kW) exceeds facility load "
                f"({p_dc_load} kW) at step {idx}."
            )
        if p_meter < 0.0:
            p_meter = 0.0

        e_meter = p_meter * dt_hours
        e_ren_avail = renewable_kw[idx] * dt_hours
        e_onsite_used = min(e_meter, e_ren_avail)
        e_grid_imp = max(0.0, e_meter - e_onsite_used)

        pue_marg = (
            (1.0 / eta_ups_path)
            + (1.0 / cop)
            + (capture_fraction * hp_elec_per_kw_captured)
        )

        cop_series.append(cop)
        pue_marginal_series.append(pue_marg)
        p_cooling_series.append(p_cool)
        p_elec_loss_series.append(p_el_loss)
        p_hp_boost_series.append(p_hp)
        p_dc_load_series.append(p_dc_load)
        q_captured_series.append(q_cap)
        q_rejected_series.append(q_rej)
        q_reused_dh_series.append(q_dh)
        e_meter_steps.append(e_meter)
        e_onsite_ren_steps.append(e_onsite_used)
        e_grid_import_steps.append(e_grid_imp)
        co2_steps.append(e_grid_imp * (1.0 - grid_ren_share) * grid_ef_series[idx])
        water_steps.append(q_rej * dt_hours * water_intensity)

    e_cooling_kwh = math.fsum(p_cooling_series) * dt_hours
    e_elec_loss_kwh = math.fsum(p_elec_loss_series) * dt_hours
    e_aux_kwh = aux_load_kw * horizon * dt_hours
    e_hp_boost_kwh = math.fsum(p_hp_boost_series) * dt_hours

    e_ups_chg_kwh = math.fsum(ups_charge_kw) * dt_hours
    e_ups_dis_kwh = math.fsum(ups_discharge_kw) * dt_hours
    e_ups_batt_loss_kwh = (1.0 - ups_eta_chg) * e_ups_chg_kwh + (
        (1.0 / ups_eta_dis) - 1.0
    ) * e_ups_dis_kwh

    e_total_kwh = math.fsum(
        [
            e_it_kwh,
            e_cooling_kwh,
            e_elec_loss_kwh,
            e_aux_kwh,
            e_hp_boost_kwh,
            e_ups_batt_loss_kwh,
        ]
    )
    e_meter_kwh = math.fsum(e_meter_steps)
    e_onsite_ren_used_kwh = math.fsum(e_onsite_ren_steps)
    e_grid_import_kwh = math.fsum(e_grid_import_steps)
    e_renewable_kwh = min(
        e_total_kwh,
        math.fsum([e_onsite_ren_used_kwh, grid_ren_share * e_grid_import_kwh]),
    )

    total_co2_kg = math.fsum(co2_steps)
    total_water_liters = math.fsum(water_steps)

    q_it_heat_kwh = e_it_kwh
    q_waste_captured_kwh = math.fsum(q_captured_series) * dt_hours
    q_waste_rejected_kwh = math.fsum(q_rejected_series) * dt_hours
    q_reused_dh_kwh = math.fsum(q_reused_dh_series) * dt_hours
    q_hp_boost_elec_kwh = e_hp_boost_kwh

    pue = e_total_kwh / e_it_kwh
    pue_excluding_hp = (e_total_kwh - e_hp_boost_kwh) / e_it_kwh
    ref = e_renewable_kwh / e_total_kwh
    erf = q_reused_dh_kwh / e_total_kwh
    erf_capture_only = q_waste_captured_kwh / e_total_kwh
    cue_kg_per_kwh = total_co2_kg / e_it_kwh
    wue_l_per_kwh = total_water_liters / e_it_kwh

    thermal_scale = max(q_it_heat_kwh, q_reused_dh_kwh, 1.0)
    thermal_it_ok = _is_close(
        q_it_heat_kwh,
        q_waste_captured_kwh + q_waste_rejected_kwh,
        scale=thermal_scale,
    )
    thermal_dh_ok = _is_close(
        q_reused_dh_kwh,
        q_waste_captured_kwh + q_hp_boost_elec_kwh,
        scale=thermal_scale,
    )
    if hp_boost_active and hp_cop is not None:
        hp_cop_ok = _is_close(
            q_hp_boost_elec_kwh,
            q_reused_dh_kwh / hp_cop,
            scale=thermal_scale,
        )
    else:
        hp_cop_ok = _is_close(q_hp_boost_elec_kwh, 0.0, scale=thermal_scale)
    thermal_reconciled = thermal_it_ok and thermal_dh_ok and hp_cop_ok

    e_components_sum = math.fsum(
        [
            e_it_kwh,
            e_cooling_kwh,
            e_elec_loss_kwh,
            e_aux_kwh,
            e_hp_boost_kwh,
            e_ups_batt_loss_kwh,
        ]
    )
    electrical_reconciled = _is_close(
        e_total_kwh, e_components_sum, scale=max(e_total_kwh, 1.0)
    )

    cop_avg = math.fsum(cop_series) / horizon

    return {
        "pue": pue,
        "pue_excluding_hp": pue_excluding_hp,
        "ref": ref,
        "erf": erf,
        "erf_capture_only": erf_capture_only,
        "cue_kg_per_kwh": cue_kg_per_kwh,
        "wue_l_per_kwh": wue_l_per_kwh,
        "e_it_kwh": e_it_kwh,
        "e_cooling_kwh": e_cooling_kwh,
        "e_elec_loss_kwh": e_elec_loss_kwh,
        "e_aux_kwh": e_aux_kwh,
        "e_hp_boost_kwh": e_hp_boost_kwh,
        "e_ups_battery_loss_kwh": e_ups_batt_loss_kwh,
        "e_total_kwh": e_total_kwh,
        "e_meter_kwh": e_meter_kwh,
        "e_onsite_renewable_used_kwh": e_onsite_ren_used_kwh,
        "e_grid_import_kwh": e_grid_import_kwh,
        "e_renewable_kwh": e_renewable_kwh,
        "total_co2_kg": total_co2_kg,
        "total_water_liters": total_water_liters,
        "q_it_heat_kwh": q_it_heat_kwh,
        "q_waste_captured_kwh": q_waste_captured_kwh,
        "q_waste_rejected_kwh": q_waste_rejected_kwh,
        "q_reused_dh_kwh": q_reused_dh_kwh,
        "q_hp_boost_elec_kwh": q_hp_boost_elec_kwh,
        "cooling_type": cfg["cooling_type"],
        "cop_cooling_avg": cop_avg,
        "cop_cooling_min": min(cop_series),
        "cop_cooling_max": max(cop_series),
        "hp_boost_active": hp_boost_active,
        "hp_cop": hp_cop,
        "t_capture_c": cfg["t_capture_c"],
        "t_dh_supply_c": cfg["t_dh_supply_c"],
        "thermal_reconciled": thermal_reconciled,
        "electrical_reconciled": electrical_reconciled,
        "cop_cooling_series": cop_series,
        "pue_marginal_series": pue_marginal_series,
        "p_cooling_kw_series": p_cooling_series,
        "p_elec_loss_kw_series": p_elec_loss_series,
        "p_hp_boost_kw_series": p_hp_boost_series,
        "p_dc_load_kw_series": p_dc_load_series,
        "q_waste_captured_kw_series": q_captured_series,
        "q_waste_rejected_kw_series": q_rejected_series,
        "q_reused_dh_kw_series": q_reused_dh_series,
    }


# ---------------------------------------------------------------------------
# Deferrable compute workload validation & scheduling
# ---------------------------------------------------------------------------
def _parse_deferrable_workloads(
    raw_workloads: Any,
    horizon: int,
    dt_hours: float,
) -> list[dict[str, Any]]:
    if raw_workloads is None:
        return []
    if isinstance(raw_workloads, (str, bytes, dict)) or not isinstance(
        raw_workloads, Sequence
    ):
        raise ValueError("'deferrable_workloads' must be a sequence of dicts.")

    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_workloads):
        job = _require_dict(item, f"deferrable_workloads[{idx}]")
        raw_id = job.get("job_id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(
                f"'deferrable_workloads[{idx}].job_id' must be a non-empty string."
            )
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate deferrable workload job_id: {raw_id!r}.")
        seen_ids.add(raw_id)

        if "release_step" not in job or "deadline_step" not in job:
            raise ValueError(
                f"Workload {raw_id!r} must specify 'release_step' and 'deadline_step'."
            )
        if "energy_kwh" not in job or "p_max_kw" not in job:
            raise ValueError(
                f"Workload {raw_id!r} must specify 'energy_kwh' and 'p_max_kw'."
            )

        release_step = _require_int(
            job["release_step"],
            f"workload[{raw_id}].release_step",
            min_value=0,
            max_value=horizon - 1,
        )
        deadline_step = _require_int(
            job["deadline_step"],
            f"workload[{raw_id}].deadline_step",
            min_value=release_step + 1,
            max_value=horizon,
        )
        energy_kwh = _require_finite_float(
            job["energy_kwh"],
            f"workload[{raw_id}].energy_kwh",
            min_value=0.0,
        )
        p_max_kw = _require_finite_float(
            job["p_max_kw"],
            f"workload[{raw_id}].p_max_kw",
            min_value=0.0,
            strict_min=(energy_kwh > 0.0),
        )
        max_window_kwh = (deadline_step - release_step) * dt_hours * p_max_kw
        if energy_kwh > max_window_kwh + max(1e-12, 1e-9 * max_window_kwh):
            raise ValueError(
                f"Workload {raw_id!r} is infeasible: requires {energy_kwh} kWh "
                f"in [{release_step}, {deadline_step}) with max capacity "
                f"{max_window_kwh} kWh."
            )

        parsed.append(
            {
                "job_id": raw_id,
                "release_step": release_step,
                "deadline_step": deadline_step,
                "energy_kwh": energy_kwh,
                "p_max_kw": p_max_kw,
            }
        )
    return parsed


def _augment_workload_allocation(
    target_job_idx: int,
    rem_kw: float,
    jobs: list[dict[str, Any]],
    job_alloc: list[dict[int, float]],
    free_headroom_kw: list[float],
    slot_cost: list[float],
    mode: str,
) -> float:
    """Reallocate already-placed job power via BFS augmenting paths to satisfy SLA."""
    slot_owners: dict[int, list[int]] = {}
    for j_idx, alloc in enumerate(job_alloc):
        for step, kw in alloc.items():
            if kw > 1e-12:
                slot_owners.setdefault(step, []).append(j_idx)

    while rem_kw > 1e-12:
        # BFS over bipartite graph: ("job", j_idx) <-> ("slot", step)
        queue: deque[tuple[str, int]] = deque([("job", target_job_idx)])
        parent: dict[tuple[str, int], tuple[tuple[str, int], float]] = {}
        visited_jobs: set[int] = {target_job_idx}
        visited_slots: set[int] = set()
        sink_slot: int | None = None

        while queue and sink_slot is None:
            kind, node = queue.popleft()
            if kind == "job":
                job = jobs[node]
                p_max = float(job["p_max_kw"])
                alloc_u = job_alloc[node]
                r_step = int(job["release_step"])
                d_step = int(job["deadline_step"])
                steps = list(range(r_step, d_step))
                if mode == "flexible":
                    steps.sort(key=lambda t: (slot_cost[t], t))
                for t in steps:
                    if t in visited_slots:
                        continue
                    cap_add = p_max - alloc_u.get(t, 0.0)
                    if cap_add <= 1e-12:
                        continue
                    visited_slots.add(t)
                    parent[("slot", t)] = (("job", node), cap_add)
                    if free_headroom_kw[t] > 1e-12:
                        sink_slot = t
                        break
                    queue.append(("slot", t))
            else:
                for owner in slot_owners.get(node, ()):
                    if owner in visited_jobs:
                        continue
                    placed = job_alloc[owner].get(node, 0.0)
                    if placed <= 1e-12:
                        continue
                    visited_jobs.add(owner)
                    parent[("job", owner)] = (("slot", node), placed)
                    queue.append(("job", owner))

        if sink_slot is None:
            return rem_kw

        # Trace bottleneck along augmenting path
        path: list[tuple[tuple[str, int], tuple[str, int]]] = []
        bottleneck = min(rem_kw, free_headroom_kw[sink_slot])
        cur: tuple[str, int] = ("slot", sink_slot)
        while cur != ("job", target_job_idx):
            prev, cap = parent[cur]
            if cap < bottleneck:
                bottleneck = cap
            path.append((prev, cur))
            cur = prev

        # Apply augmentation
        free_headroom_kw[sink_slot] -= bottleneck
        if free_headroom_kw[sink_slot] < 0.0:
            free_headroom_kw[sink_slot] = 0.0
        for prev, nxt in path:
            if prev[0] == "job" and nxt[0] == "slot":
                j_u, step_t = prev[1], nxt[1]
                prev_val = job_alloc[j_u].get(step_t, 0.0)
                job_alloc[j_u][step_t] = prev_val + bottleneck
                if prev_val <= 1e-12:
                    slot_owners.setdefault(step_t, []).append(j_u)
            else:
                step_t, j_v = prev[1], nxt[1]
                new_val = job_alloc[j_v][step_t] - bottleneck
                if new_val <= 1e-12:
                    job_alloc[j_v].pop(step_t, None)
                else:
                    job_alloc[j_v][step_t] = new_val

        rem_kw -= bottleneck

    return rem_kw


def _step_var_cost(x_def: float, g_cost: float, ren_it: float) -> float:
    """Exact variable grid+carbon cost rate (EUR/h) for deferrable IT power x_def."""
    return g_cost * max(0.0, x_def - ren_it)


def _total_schedule_var_cost(
    job_alloc: list[dict[int, float]],
    horizon: int,
    grid_marginal_cost_per_kwh_it: list[float],
    surplus_ren_it_kw: list[float],
    dt_hours: float,
) -> float:
    """Compute exact variable grid+carbon cost (EUR) of a workload allocation."""
    total_def = [0.0] * horizon
    for alloc in job_alloc:
        for step, kw in alloc.items():
            if kw > 1e-12:
                total_def[step] += kw
    return (
        math.fsum(
            _step_var_cost(
                total_def[t],
                grid_marginal_cost_per_kwh_it[t],
                surplus_ren_it_kw[t],
            )
            for t in range(horizon)
        )
        * dt_hours
    )


def _improve_concave_allocations(
    jobs: list[dict[str, Any]],
    job_alloc: list[dict[int, float]],
    base_it_kw: list[float],
    p_it_max_kw: float,
    grid_marginal_cost_per_kwh_it: list[float],
    surplus_ren_it_kw: list[float],
    *,
    max_passes: int = 8,
) -> None:
    """Bounded post-allocation local search for concave negative-price + PV steps.

    Only invoked when at least one step has both ``g_cost < 0`` and behind-the-meter
    PV surplus ``surplus_ren_it_kw[t] > 0``. Uses exact piecewise-linear breakpoints
    for single-job pairwise swaps plus collective multi-job pushes across PV kinks.
    """
    horizon = len(base_it_kw)
    total_def = [0.0] * horizon
    for alloc in job_alloc:
        for step, kw in alloc.items():
            if kw > 1e-12:
                total_def[step] += kw
    free_headroom = [p_it_max_kw - base_it_kw[t] - total_def[t] for t in range(horizon)]

    neg_pv_steps = [
        t
        for t in range(horizon)
        if grid_marginal_cost_per_kwh_it[t] < 0.0 and surplus_ren_it_kw[t] > 1e-12
    ]
    if not neg_pv_steps:
        return

    # Precompute candidate destination steps per job (exact for windows <= 256 steps,
    # bounded O(1) candidate subset for very long windows).
    job_dests: list[list[int]] = []
    for job in jobs:
        r_step = int(job["release_step"])
        d_step = int(job["deadline_step"])
        if d_step - r_step <= 256:
            job_dests.append(list(range(r_step, d_step)))
        else:
            win_neg_pv = [t for t in neg_pv_steps if r_step <= t < d_step]
            by_price = sorted(
                range(r_step, d_step),
                key=lambda t: (grid_marginal_cost_per_kwh_it[t], t),
            )[:64]
            by_pv = sorted(
                (t for t in range(r_step, d_step) if surplus_ren_it_kw[t] > 1e-12),
                key=lambda t: (-surplus_ren_it_kw[t], t),
            )[:64]
            job_dests.append(sorted(set(win_neg_pv) | set(by_price) | set(by_pv)))

    for _ in range(max_passes):
        improved = False

        # Pass A: Exact single-job pairwise swaps over piecewise-linear breakpoints
        for j_idx, job in enumerate(jobs):
            p_max_kw = float(job["p_max_kw"])
            alloc = job_alloc[j_idx]
            if not alloc:
                continue
            dests = job_dests[j_idx]
            for _swap_iter in range(len(dests) * 2):
                best_delta_c = -1e-12
                best_move: tuple[int, int, float] | None = None
                active_src = [b for b, kw in alloc.items() if kw > 1e-12]
                for b in active_src:
                    kw_b = alloc[b]
                    g_b = grid_marginal_cost_per_kwh_it[b]
                    h_b = surplus_ren_it_kw[b]
                    xb = total_def[b]
                    cost_b_old = _step_var_cost(xb, g_b, h_b)
                    for a in dests:
                        if a == b:
                            continue
                        cap_a = min(p_max_kw - alloc.get(a, 0.0), free_headroom[a])
                        max_d = min(kw_b, cap_a)
                        if max_d <= 1e-12:
                            continue
                        g_a = grid_marginal_cost_per_kwh_it[a]
                        h_a = surplus_ren_it_kw[a]
                        xa = total_def[a]
                        old_pair = cost_b_old + _step_var_cost(xa, g_a, h_a)

                        # Piecewise-linear optimum on [0, max_d] occurs at an endpoint
                        # or an interior PV kink (xb - h_b or h_a - xa).
                        candidates = [max_d]
                        kink_b = xb - h_b
                        if 1e-12 < kink_b < max_d - 1e-12:
                            candidates.append(kink_b)
                        kink_a = h_a - xa
                        if 1e-12 < kink_a < max_d - 1e-12:
                            candidates.append(kink_a)

                        for d_val in candidates:
                            new_pair = _step_var_cost(
                                xb - d_val, g_b, h_b
                            ) + _step_var_cost(xa + d_val, g_a, h_a)
                            dc = new_pair - old_pair
                            if dc < best_delta_c:
                                best_delta_c = dc
                                best_move = (b, a, d_val)

                if best_move is None:
                    break
                b_pick, a_pick, d_pick = best_move
                new_b = alloc[b_pick] - d_pick
                if new_b <= 1e-12:
                    alloc.pop(b_pick, None)
                else:
                    alloc[b_pick] = new_b
                alloc[a_pick] = alloc.get(a_pick, 0.0) + d_pick
                total_def[b_pick] -= d_pick
                if total_def[b_pick] < 0.0:
                    total_def[b_pick] = 0.0
                total_def[a_pick] += d_pick
                free_headroom[b_pick] += d_pick
                free_headroom[a_pick] = max(0.0, free_headroom[a_pick] - d_pick)
                improved = True

        # Pass B: Collective multi-job push across PV barrier into each neg_pv step
        for a in neg_pv_steps:
            if free_headroom[a] <= 1e-12:
                continue
            g_a = grid_marginal_cost_per_kwh_it[a]
            h_a = surplus_ren_it_kw[a]
            # Gather eligible (job, source_step) moves into step a
            moves: list[tuple[float, int, int, float]] = []
            for j_idx, job in enumerate(jobs):
                r_step = int(job["release_step"])
                d_step = int(job["deadline_step"])
                if not (r_step <= a < d_step):
                    continue
                p_max_kw = float(job["p_max_kw"])
                alloc = job_alloc[j_idx]
                job_room_a = p_max_kw - alloc.get(a, 0.0)
                if job_room_a <= 1e-12:
                    continue
                for b, kw_b in alloc.items():
                    if b == a or kw_b <= 1e-12:
                        continue
                    g_b = grid_marginal_cost_per_kwh_it[b]
                    h_b = surplus_ren_it_kw[b]
                    # Prefer draining steps with highest marginal cost first
                    unit_save = g_b if total_def[b] > h_b + 1e-12 else 0.0
                    moves.append((-unit_save, j_idx, b, kw_b))

            if not moves:
                continue
            moves.sort(key=lambda item: (item[0], item[1], item[2]))

            sim_total_a = total_def[a]
            sim_free_a = free_headroom[a]
            sim_job_room: dict[int, float] = {}
            sim_src_def: dict[int, float] = {}
            applied: list[tuple[int, int, float]] = []
            cum_delta = 0.0
            best_prefix_delta = -1e-12
            best_prefix_len = 0

            for _, j_idx, b, kw_b in moves:
                if sim_free_a <= 1e-12:
                    break
                if j_idx not in sim_job_room:
                    p_max_kw = float(jobs[j_idx]["p_max_kw"])
                    sim_job_room[j_idx] = p_max_kw - job_alloc[j_idx].get(a, 0.0)
                take = min(kw_b, sim_job_room[j_idx], sim_free_a)
                if take <= 1e-12:
                    continue
                cur_b = sim_src_def.get(b, total_def[b])
                g_b = grid_marginal_cost_per_kwh_it[b]
                h_b = surplus_ren_it_kw[b]
                old_c = _step_var_cost(sim_total_a, g_a, h_a) + _step_var_cost(
                    cur_b, g_b, h_b
                )
                new_c = _step_var_cost(sim_total_a + take, g_a, h_a) + _step_var_cost(
                    cur_b - take, g_b, h_b
                )
                cum_delta += new_c - old_c
                sim_total_a += take
                sim_free_a -= take
                sim_job_room[j_idx] -= take
                sim_src_def[b] = cur_b - take
                applied.append((j_idx, b, take))
                if cum_delta < best_prefix_delta:
                    best_prefix_delta = cum_delta
                    best_prefix_len = len(applied)

            if best_prefix_len > 0:
                for j_idx, b, take in applied[:best_prefix_len]:
                    alloc = job_alloc[j_idx]
                    new_b = alloc[b] - take
                    if new_b <= 1e-12:
                        alloc.pop(b, None)
                    else:
                        alloc[b] = new_b
                    alloc[a] = alloc.get(a, 0.0) + take
                    total_def[b] = max(0.0, total_def[b] - take)
                    total_def[a] += take
                    free_headroom[b] += take
                    free_headroom[a] = max(0.0, free_headroom[a] - take)
                improved = True

        if not improved:
            break


def _build_raw_workload_allocation(
    jobs: list[dict[str, Any]],
    base_it_kw: list[float],
    p_it_max_kw: float,
    dt_hours: float,
    grid_marginal_cost_per_kwh_it: list[float],
    surplus_ren_it_kw: list[float],
    mode: str,
) -> list[dict[int, float]]:
    """Build initial feasible workload allocation for 'flexible' or 'asap' mode."""
    free_headroom_kw = [p_it_max_kw - b for b in base_it_kw]
    ren_headroom_kw = list(surplus_ren_it_kw)
    current_it_kw = list(base_it_kw)
    job_alloc: list[dict[int, float]] = [{} for _ in jobs]

    # Schedule tightest-window jobs first to maximize feasibility and avoid contention
    order = sorted(
        range(len(jobs)),
        key=lambda idx: (
            int(jobs[idx]["deadline_step"]) - int(jobs[idx]["release_step"]),
            int(jobs[idx]["deadline_step"]),
            str(jobs[idx]["job_id"]),
        ),
    )

    for j_idx in order:
        job = jobs[j_idx]
        r_step = int(job["release_step"])
        d_step = int(job["deadline_step"])
        energy_kwh = float(job["energy_kwh"])
        p_max_kw = float(job["p_max_kw"])
        if energy_kwh <= 0.0:
            continue

        rem_kw = energy_kwh / dt_hours

        if mode == "asap":
            for t in range(r_step, d_step):
                if rem_kw <= 1e-12:
                    break
                take = min(rem_kw, p_max_kw, free_headroom_kw[t])
                if take > 1e-12:
                    job_alloc[j_idx][t] = take
                    free_headroom_kw[t] -= take
                    ren_headroom_kw[t] = max(0.0, ren_headroom_kw[t] - take)
                    current_it_kw[t] += take
                    rem_kw -= take
        else:
            convex_tranches: list[tuple[float, float, int, bool]] = []
            neg_pv_steps: list[int] = []
            for t in range(r_step, d_step):
                g_cost = grid_marginal_cost_per_kwh_it[t]
                if g_cost < 0.0 and ren_headroom_kw[t] > 1e-12:
                    neg_pv_steps.append(t)
                else:
                    if g_cost > 0.0 and ren_headroom_kw[t] > 1e-12:
                        convex_tranches.append((0.0, current_it_kw[t], t, True))
                    convex_tranches.append((g_cost, current_it_kw[t], t, False))
            convex_tranches.sort(
                key=lambda item: (round(item[0], 12), item[1], item[2])
            )

            if not neg_pv_steps:
                for _, _, t, is_ren_tranche in convex_tranches:
                    if rem_kw <= 1e-12:
                        break
                    already = job_alloc[j_idx].get(t, 0.0)
                    cap_job = p_max_kw - already
                    if cap_job <= 1e-12 or free_headroom_kw[t] <= 1e-12:
                        continue
                    if is_ren_tranche:
                        take = min(
                            rem_kw, cap_job, free_headroom_kw[t], ren_headroom_kw[t]
                        )
                    else:
                        take = min(rem_kw, cap_job, free_headroom_kw[t])
                    if take > 1e-12:
                        job_alloc[j_idx][t] = already + take
                        free_headroom_kw[t] -= take
                        ren_headroom_kw[t] = max(0.0, ren_headroom_kw[t] - take)
                        current_it_kw[t] += take
                        rem_kw -= take
            else:
                conv_idx = 0
                n_conv = len(convex_tranches)
                while rem_kw > 1e-12:
                    best_conv: tuple[float, float, int, bool, float] | None = None
                    while conv_idx < n_conv:
                        c_val, _, c_t, c_is_ren = convex_tranches[conv_idx]
                        already = job_alloc[j_idx].get(c_t, 0.0)
                        cap_t = min(rem_kw, p_max_kw - already, free_headroom_kw[c_t])
                        if c_is_ren:
                            cap_t = min(cap_t, ren_headroom_kw[c_t])
                        if cap_t <= 1e-12:
                            conv_idx += 1
                            continue
                        best_conv = (c_val, current_it_kw[c_t], c_t, c_is_ren, cap_t)
                        break

                    best_neg: tuple[float, float, int, float] | None = None
                    for n_t in neg_pv_steps:
                        already = job_alloc[j_idx].get(n_t, 0.0)
                        cap_t = min(rem_kw, p_max_kw - already, free_headroom_kw[n_t])
                        if cap_t <= 1e-12:
                            continue
                        pv_avail = ren_headroom_kw[n_t]
                        grid_part = max(0.0, cap_t - pv_avail)
                        avg_cost = (
                            grid_marginal_cost_per_kwh_it[n_t] * grid_part / cap_t
                        )
                        cand = (avg_cost, current_it_kw[n_t], n_t, cap_t)
                        if best_neg is None or (
                            round(cand[0], 12),
                            cand[1],
                            cand[2],
                        ) < (round(best_neg[0], 12), best_neg[1], best_neg[2]):
                            best_neg = cand

                    if best_conv is None and best_neg is None:
                        break

                    use_neg = False
                    if best_conv is None:
                        use_neg = True
                    elif best_neg is not None:
                        use_neg = (
                            round(best_neg[0], 12),
                            best_neg[1],
                            best_neg[2],
                        ) < (round(best_conv[0], 12), best_conv[1], best_conv[2])

                    if use_neg and best_neg is not None:
                        _, _, t_pick, take = best_neg
                        already = job_alloc[j_idx].get(t_pick, 0.0)
                        job_alloc[j_idx][t_pick] = already + take
                        free_headroom_kw[t_pick] -= take
                        ren_headroom_kw[t_pick] = max(
                            0.0, ren_headroom_kw[t_pick] - take
                        )
                        current_it_kw[t_pick] += take
                        rem_kw -= take
                    elif best_conv is not None:
                        _, _, t_pick, _, take = best_conv
                        already = job_alloc[j_idx].get(t_pick, 0.0)
                        job_alloc[j_idx][t_pick] = already + take
                        free_headroom_kw[t_pick] -= take
                        ren_headroom_kw[t_pick] = max(
                            0.0, ren_headroom_kw[t_pick] - take
                        )
                        current_it_kw[t_pick] += take
                        rem_kw -= take
                        conv_idx += 1

        if rem_kw > 1e-12:
            rem_kw = _augment_workload_allocation(
                j_idx,
                rem_kw,
                jobs,
                job_alloc,
                free_headroom_kw,
                grid_marginal_cost_per_kwh_it,
                mode,
            )
            if rem_kw > 1e-9:
                raise ValueError(
                    f"Aggregate IT rack ceiling ({p_it_max_kw} kW) cannot satisfy "
                    f"SLA for workload {job['job_id']!r} "
                    f"({rem_kw * dt_hours:.6f} kWh unscheduled)."
                )

    return job_alloc


def _schedule_deferrable_workloads(
    jobs: list[dict[str, Any]],
    base_it_kw: list[float],
    p_it_max_kw: float,
    dt_hours: float,
    grid_marginal_cost_per_kwh_it: list[float],
    surplus_ren_it_kw: list[float],
    mode: str,
) -> tuple[list[float], dict[str, dict[str, Any]], float, float, bool, bool]:
    horizon = len(base_it_kw)
    if not jobs:
        return ([0.0] * horizon, {}, 0.0, 0.0, True, True)

    job_alloc = _build_raw_workload_allocation(
        jobs,
        base_it_kw,
        p_it_max_kw,
        dt_hours,
        grid_marginal_cost_per_kwh_it,
        surplus_ren_it_kw,
        mode,
    )

    if mode == "flexible":
        has_neg_pv = any(
            g < 0.0 and h > 1e-12
            for g, h in zip(
                grid_marginal_cost_per_kwh_it, surplus_ren_it_kw, strict=True
            )
        )
        if has_neg_pv:
            _improve_concave_allocations(
                jobs,
                job_alloc,
                base_it_kw,
                p_it_max_kw,
                grid_marginal_cost_per_kwh_it,
                surplus_ren_it_kw,
            )
            flex_cost = _total_schedule_var_cost(
                job_alloc,
                horizon,
                grid_marginal_cost_per_kwh_it,
                surplus_ren_it_kw,
                dt_hours,
            )
            asap_alloc = _build_raw_workload_allocation(
                jobs,
                base_it_kw,
                p_it_max_kw,
                dt_hours,
                grid_marginal_cost_per_kwh_it,
                surplus_ren_it_kw,
                "asap",
            )
            _improve_concave_allocations(
                jobs,
                asap_alloc,
                base_it_kw,
                p_it_max_kw,
                grid_marginal_cost_per_kwh_it,
                surplus_ren_it_kw,
            )
            asap_cost = _total_schedule_var_cost(
                asap_alloc,
                horizon,
                grid_marginal_cost_per_kwh_it,
                surplus_ren_it_kw,
                dt_hours,
            )
            if asap_cost < flex_cost - 1e-12:
                job_alloc = asap_alloc

    p_def_series = [0.0] * horizon
    job_schedules: dict[str, dict[str, Any]] = {}
    all_slas_met = True
    req_list: list[float] = []
    sched_list: list[float] = []

    for j_idx, job in enumerate(jobs):
        jid = str(job["job_id"])
        r_step = int(job["release_step"])
        d_step = int(job["deadline_step"])
        req_kwh = float(job["energy_kwh"])
        p_max_kw = float(job["p_max_kw"])
        alloc = job_alloc[j_idx]
        active_steps: list[tuple[int, float]] = []
        within_window = True
        within_pmax = True

        for t in sorted(alloc):
            kw = alloc[t]
            if kw <= 1e-12:
                continue
            if t < r_step or t >= d_step:
                within_window = False
            if kw > p_max_kw + max(1e-12, 1e-9 * p_max_kw):
                within_pmax = False
            p_def_series[t] += kw
            active_steps.append((t, kw))

        sched_kwh = math.fsum(kw for _, kw in active_steps) * dt_hours
        energy_ok = _is_close(sched_kwh, req_kwh, scale=max(req_kwh, 1.0))
        sla_met = energy_ok and within_window and within_pmax
        if not sla_met:
            all_slas_met = False

        req_list.append(req_kwh)
        sched_list.append(sched_kwh)
        job_schedules[jid] = {
            "release_step": r_step,
            "deadline_step": d_step,
            "requested_energy_kwh": req_kwh,
            "scheduled_energy_kwh": sched_kwh,
            "sla_met": sla_met,
            "peak_kw": max((kw for _, kw in active_steps), default=0.0),
            "active_steps": active_steps,
        }

    total_req_kwh = math.fsum(req_list)
    total_sched_kwh = math.fsum(sched_list)
    deferrable_reconciled = _is_close(
        total_sched_kwh, total_req_kwh, scale=max(total_req_kwh, 1.0)
    )

    return (
        p_def_series,
        job_schedules,
        total_req_kwh,
        total_sched_kwh,
        deferrable_reconciled,
        all_slas_met,
    )


# ---------------------------------------------------------------------------
# N+1 UPS lithium-ion battery dispatch (peak shaving + arbitrage)
# ---------------------------------------------------------------------------
def _parse_ups_config(
    raw_ups: Any,
    peak_it_kw: float,
) -> dict[str, Any]:
    if raw_ups is None:
        return {"enabled": False}

    ups = _require_dict(raw_ups, "ups")
    enabled = _require_bool(ups.get("enabled", True), "ups.enabled")
    if not enabled:
        return {"enabled": False}

    if "capacity_kwh" not in ups:
        raise ValueError("'ups.capacity_kwh' is required when UPS is enabled.")
    capacity_kwh = _require_finite_float(
        ups["capacity_kwh"], "ups.capacity_kwh", min_value=0.0, strict_min=True
    )
    p_charge_max_kw = _require_finite_float(
        ups.get("p_charge_max_kw", capacity_kwh),
        "ups.p_charge_max_kw",
        min_value=0.0,
    )
    p_discharge_max_kw = _require_finite_float(
        ups.get("p_discharge_max_kw", capacity_kwh),
        "ups.p_discharge_max_kw",
        min_value=0.0,
    )
    eta_charge = _require_finite_float(
        ups.get("eta_charge", _DEFAULT_UPS_ETA_CHARGE),
        "ups.eta_charge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_discharge = _require_finite_float(
        ups.get("eta_discharge", _DEFAULT_UPS_ETA_DISCHARGE),
        "ups.eta_discharge",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    if "soc_min_kwh" in ups and ups["soc_min_kwh"] is not None:
        soc_min_kwh = _require_finite_float(
            ups["soc_min_kwh"],
            "ups.soc_min_kwh",
            min_value=0.0,
            max_value=capacity_kwh,
        )
    else:
        soc_min_frac = _require_finite_float(
            ups.get("soc_min_fraction", _DEFAULT_UPS_SOC_MIN_FRACTION),
            "ups.soc_min_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_min_kwh = soc_min_frac * capacity_kwh

    if "soc_max_kwh" in ups and ups["soc_max_kwh"] is not None:
        soc_max_kwh = _require_finite_float(
            ups["soc_max_kwh"],
            "ups.soc_max_kwh",
            min_value=soc_min_kwh,
            max_value=capacity_kwh,
        )
    else:
        soc_max_frac = _require_finite_float(
            ups.get("soc_max_fraction", _DEFAULT_UPS_SOC_MAX_FRACTION),
            "ups.soc_max_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_max_kwh = soc_max_frac * capacity_kwh
        if soc_max_kwh < soc_min_kwh:
            raise ValueError(
                f"'ups.soc_max_kwh' ({soc_max_kwh}) must be >= "
                f"'ups.soc_min_kwh' ({soc_min_kwh})."
            )

    autonomy_minutes = _require_finite_float(
        ups.get("autonomy_minutes", _DEFAULT_UPS_AUTONOMY_MINUTES),
        "ups.autonomy_minutes",
        min_value=0.0,
    )
    if ups.get("critical_it_kw") is not None:
        critical_it_kw = _require_finite_float(
            ups["critical_it_kw"], "ups.critical_it_kw", min_value=0.0
        )
    else:
        critical_it_kw = peak_it_kw

    autonomy_energy_kwh = critical_it_kw * (autonomy_minutes / 60.0) / eta_discharge
    soc_reserve_min_kwh = soc_min_kwh + autonomy_energy_kwh
    cap_tol = max(1e-12, 1e-9 * max(capacity_kwh, 1.0))

    if soc_reserve_min_kwh > soc_max_kwh + cap_tol:
        raise ValueError(
            f"Insufficient UPS capacity for mandatory N+1 autonomy reserve: "
            f"requires {soc_reserve_min_kwh:.3f} kWh (floor {soc_min_kwh:.3f} + "
            f"autonomy {autonomy_energy_kwh:.3f}), max SoC is {soc_max_kwh:.3f} kWh."
        )
    if soc_reserve_min_kwh > soc_max_kwh:
        soc_reserve_min_kwh = soc_max_kwh

    if "soc_initial_kwh" in ups and ups["soc_initial_kwh"] is not None:
        soc_initial_kwh = _require_finite_float(
            ups["soc_initial_kwh"],
            "ups.soc_initial_kwh",
            min_value=0.0,
            max_value=capacity_kwh,
        )
    elif "soc_initial_fraction" in ups and ups["soc_initial_fraction"] is not None:
        soc_init_frac = _require_finite_float(
            ups["soc_initial_fraction"],
            "ups.soc_initial_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        soc_initial_kwh = soc_init_frac * capacity_kwh
    else:
        soc_initial_kwh = soc_reserve_min_kwh + 0.5 * (
            soc_max_kwh - soc_reserve_min_kwh
        )

    if soc_initial_kwh < soc_reserve_min_kwh - cap_tol:
        raise ValueError(
            f"Initial UPS SoC ({soc_initial_kwh:.3f} kWh) is below mandatory "
            f"N+1 outage autonomy reserve floor ({soc_reserve_min_kwh:.3f} kWh)."
        )
    if soc_initial_kwh > soc_max_kwh + cap_tol:
        raise ValueError(
            f"Initial UPS SoC ({soc_initial_kwh:.3f} kWh) exceeds maximum "
            f"UPS SoC ({soc_max_kwh:.3f} kWh)."
        )
    soc_initial_kwh = max(soc_reserve_min_kwh, min(soc_max_kwh, soc_initial_kwh))

    peak_target: float | None = None
    if ups.get("peak_shaving_target_kw") is not None:
        peak_target = _require_finite_float(
            ups["peak_shaving_target_kw"],
            "ups.peak_shaving_target_kw",
            min_value=0.0,
        )

    cycle_deg = _require_finite_float(
        ups.get("cycle_degradation_eur_per_kwh", 0.0),
        "ups.cycle_degradation_eur_per_kwh",
        min_value=0.0,
    )

    return {
        "enabled": True,
        "capacity_kwh": capacity_kwh,
        "p_charge_max_kw": p_charge_max_kw,
        "p_discharge_max_kw": p_discharge_max_kw,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "soc_min_kwh": soc_min_kwh,
        "soc_max_kwh": soc_max_kwh,
        "soc_reserve_min_kwh": soc_reserve_min_kwh,
        "autonomy_energy_kwh": autonomy_energy_kwh,
        "critical_it_kw": critical_it_kw,
        "soc_initial_kwh": soc_initial_kwh,
        "peak_shaving_target_kw": peak_target,
        "cycle_degradation_eur_per_kwh": cycle_deg,
    }


def _try_peak_shave_block(
    net_load: list[float],
    surplus_ren: list[float],
    marg_price: list[float],
    *,
    target_kw: float,
    soc_init: float,
    soc_reserve_min: float,
    soc_max: float,
    p_chg_max: float,
    p_dis_max: float,
    eta_chg: float,
    eta_dis: float,
    dt_hours: float,
    soc_margin: float,
) -> tuple[bool, list[float], list[float], list[float], float]:
    """Attempt to shave every step in a block down to <= target_kw.

    Returns ``(feasible, p_chg, p_dis, soc, extra_energy_cost_eur)``.
    """
    n = len(net_load)
    p_chg = [0.0] * n
    p_dis = [0.0] * n
    soc = [soc_init] * (n + 1)
    ren_left = list(surplus_ren)
    extra_cost = 0.0

    # Identify steps exceeding target_kw (tallest first)
    dis_steps = [j for j in range(n) if net_load[j] > target_kw + 1e-12]
    if not dis_steps:
        return (True, p_chg, p_dis, soc, 0.0)
    dis_steps.sort(key=lambda j: (-net_load[j], -marg_price[j], j))

    # Candidate charge steps with grid+PV headroom below target_kw (cheapest first)
    chg_candidates = [
        i for i in range(n) if (net_load[i] - surplus_ren[i]) < target_kw - 1e-12
    ]
    chg_candidates.sort(
        key=lambda i: (0.0 if ren_left[i] > 1e-12 else marg_price[i], net_load[i], i)
    )

    for j in dis_steps:
        need_dis_kw = net_load[j] - target_kw
        if need_dis_kw > p_dis_max + 1e-12:
            return (False, p_chg, p_dis, soc, extra_cost)
        need_dis_kw = min(need_dis_kw, p_dis_max, net_load[j])
        need_soc_kwh = need_dis_kw * dt_hours / eta_dis

        for i in chg_candidates:
            if need_soc_kwh <= 1e-12:
                break
            if i == j or p_dis[i] > 1e-12:
                continue
            headroom_grid_pv = target_kw - net_load[i] + surplus_ren[i] - p_chg[i]
            avail_chg_kw = min(p_chg_max - p_chg[i], headroom_grid_pv)
            if avail_chg_kw <= 1e-12:
                continue

            if i < j:
                max_soc_path = max(soc[i + 1 : j + 1])
                soc_cap = soc_max - max_soc_path - soc_margin
            else:
                min_soc_path = min(soc[j + 1 : i + 1])
                soc_cap = min_soc_path - soc_reserve_min - soc_margin

            if soc_cap <= 1e-12:
                continue

            max_soc_from_chg = avail_chg_kw * dt_hours * eta_chg
            delta_soc = min(need_soc_kwh, soc_cap, max_soc_from_chg)
            if delta_soc <= 1e-12:
                continue

            delta_chg_kw = delta_soc / (dt_hours * eta_chg)
            delta_dis_kw = delta_soc * eta_dis / dt_hours

            ren_used_kw = min(delta_chg_kw, ren_left[i])
            grid_used_kw = delta_chg_kw - ren_used_kw
            ren_left[i] -= ren_used_kw

            p_chg[i] += delta_chg_kw
            p_dis[j] += delta_dis_kw
            if i < j:
                for k in range(i + 1, j + 1):
                    soc[k] += delta_soc
            else:
                for k in range(j + 1, i + 1):
                    soc[k] -= delta_soc

            extra_cost += (
                grid_used_kw * dt_hours * marg_price[i]
                - delta_dis_kw * dt_hours * marg_price[j]
            )
            need_soc_kwh -= delta_soc

        if need_soc_kwh > 1e-9:
            return (False, p_chg, p_dis, soc, extra_cost)

    return (True, p_chg, p_dis, soc, extra_cost)


def _arbitrage_pass_block(
    net_load: list[float],
    surplus_ren: list[float],
    marg_price: list[float],
    p_chg: list[float],
    p_dis: list[float],
    soc: list[float],
    *,
    soc_reserve_min: float,
    soc_max: float,
    p_chg_max: float,
    p_dis_max: float,
    eta_chg: float,
    eta_dis: float,
    dt_hours: float,
    cycle_deg: float,
    peak_ceiling_kw: float | None,
    soc_margin: float,
) -> None:
    """In-place profitable PV and grid-price arbitrage pass on a block."""
    n = len(net_load)
    ren_left = [max(0.0, surplus_ren[i] - p_chg[i]) for i in range(n)]

    dis_order = sorted(range(n), key=lambda j: (-marg_price[j], -net_load[j], j))

    # Sub-pass 1: Charge from zero-cost surplus onsite PV -> discharge to positive price
    pv_chg_steps = [i for i in range(n) if ren_left[i] > 1e-12]
    if pv_chg_steps:
        pv_chg_steps.sort(key=lambda i: (net_load[i], i))
        for j in dis_order:
            if marg_price[j] <= cycle_deg + 1e-12:
                break
            if p_chg[j] > 1e-12:
                continue
            rem_dis_kw = min(p_dis_max, net_load[j]) - p_dis[j]
            if rem_dis_kw <= 1e-12:
                continue
            rem_soc = rem_dis_kw * dt_hours / eta_dis

            for i in pv_chg_steps:
                if rem_soc <= 1e-12:
                    break
                if i == j or p_dis[i] > 1e-12 or ren_left[i] <= 1e-12:
                    continue
                avail_chg_kw = min(p_chg_max - p_chg[i], ren_left[i])
                if avail_chg_kw <= 1e-12:
                    continue

                if i < j:
                    soc_cap = soc_max - max(soc[i + 1 : j + 1]) - soc_margin
                else:
                    soc_cap = min(soc[j + 1 : i + 1]) - soc_reserve_min - soc_margin
                if soc_cap <= 1e-12:
                    continue

                delta_soc = min(rem_soc, soc_cap, avail_chg_kw * dt_hours * eta_chg)
                if delta_soc <= 1e-12:
                    continue

                delta_chg_kw = delta_soc / (dt_hours * eta_chg)
                delta_dis_kw = delta_soc * eta_dis / dt_hours
                p_chg[i] += delta_chg_kw
                ren_left[i] -= delta_chg_kw
                p_dis[j] += delta_dis_kw
                if i < j:
                    for k in range(i + 1, j + 1):
                        soc[k] += delta_soc
                else:
                    for k in range(j + 1, i + 1):
                        soc[k] -= delta_soc
                rem_soc -= delta_soc

    # Sub-pass 2: Grid-to-grid price/carbon arbitrage
    chg_order = sorted(range(n), key=lambda i: (marg_price[i], net_load[i], i))
    for j in dis_order:
        if p_chg[j] > 1e-12:
            continue
        rem_dis_kw = min(p_dis_max, net_load[j]) - p_dis[j]
        if rem_dis_kw <= 1e-12:
            continue
        rem_soc = rem_dis_kw * dt_hours / eta_dis
        # Net discharge benefit per kWh of SoC after AC-throughput degradation
        dis_val_per_soc = (marg_price[j] - cycle_deg) * eta_dis

        for i in chg_order:
            if rem_soc <= 1e-12:
                break
            if ren_left[i] > 1e-12 and marg_price[i] < 0.0:
                continue
            chg_cost_per_soc = marg_price[i] / eta_chg
            if dis_val_per_soc <= chg_cost_per_soc + 1e-12:
                break
            if i == j or p_dis[i] > 1e-12:
                continue

            avail_chg_kw = p_chg_max - p_chg[i]
            if peak_ceiling_kw is not None:
                grid_headroom = (
                    peak_ceiling_kw - net_load[i] + surplus_ren[i] - p_chg[i]
                )
                avail_chg_kw = min(avail_chg_kw, grid_headroom)
            if avail_chg_kw <= 1e-12:
                continue

            if i < j:
                soc_cap = soc_max - max(soc[i + 1 : j + 1]) - soc_margin
            else:
                soc_cap = min(soc[j + 1 : i + 1]) - soc_reserve_min - soc_margin
            if soc_cap <= 1e-12:
                continue

            delta_soc = min(rem_soc, soc_cap, avail_chg_kw * dt_hours * eta_chg)
            if delta_soc <= 1e-12:
                continue

            delta_chg_kw = delta_soc / (dt_hours * eta_chg)
            delta_dis_kw = delta_soc * eta_dis / dt_hours
            p_chg[i] += delta_chg_kw
            ren_left[i] = max(0.0, ren_left[i] - delta_chg_kw)
            p_dis[j] += delta_dis_kw
            if i < j:
                for k in range(i + 1, j + 1):
                    soc[k] += delta_soc
            else:
                for k in range(j + 1, i + 1):
                    soc[k] -= delta_soc
            rem_soc -= delta_soc


def _dispatch_ups_battery(
    p_dc_load_kw: list[float],
    renewable_kw: list[float],
    marg_price: list[float],
    ups_cfg: dict[str, Any],
    *,
    dt_hours: float,
    demand_charge_eur_per_kw: float,
) -> tuple[list[float], list[float], list[float]]:
    """Dispatch N+1 UPS battery for peak shaving and price/carbon/PV arbitrage."""
    horizon = len(p_dc_load_kw)
    if not ups_cfg["enabled"]:
        return ([0.0] * horizon, [0.0] * horizon, [0.0] * (horizon + 1))

    capacity_kwh: float = ups_cfg["capacity_kwh"]
    soc_init: float = ups_cfg["soc_initial_kwh"]
    soc_reserve_min: float = ups_cfg["soc_reserve_min_kwh"]
    soc_max: float = ups_cfg["soc_max_kwh"]
    p_chg_max: float = ups_cfg["p_charge_max_kw"]
    p_dis_max: float = ups_cfg["p_discharge_max_kw"]
    eta_chg: float = ups_cfg["eta_charge"]
    eta_dis: float = ups_cfg["eta_discharge"]
    peak_target: float | None = ups_cfg["peak_shaving_target_kw"]
    cycle_deg: float = ups_cfg["cycle_degradation_eur_per_kwh"]

    soc_scale = max(capacity_kwh, 1.0)
    soc_margin = max(1e-11, 1e-11 * soc_scale)
    soc_tol = max(1e-12, 1e-9 * soc_scale)

    flex_band = soc_max - soc_reserve_min
    if flex_band <= max(1e-12, 2.0 * soc_margin) or (
        p_chg_max <= 0.0 and p_dis_max <= 0.0
    ):
        return ([0.0] * horizon, [0.0] * horizon, [soc_init] * (horizon + 1))

    net_load = [max(0.0, p_dc_load_kw[t] - renewable_kw[t]) for t in range(horizon)]
    surplus_ren = [max(0.0, renewable_kw[t] - p_dc_load_kw[t]) for t in range(horizon)]

    # Chunk long horizons into 24-hour blocks for O(T) scalability
    steps_per_day = max(1, round(24.0 / dt_hours))
    if horizon <= 168:
        blocks = [(0, horizon)]
    else:
        blocks = [
            (start, min(horizon, start + steps_per_day))
            for start in range(0, horizon, steps_per_day)
        ]

    # Determine horizon-wide peak shaving target if requested or incentivized
    chosen_target: float | None = None
    global_peak = max(net_load)

    if peak_target is not None or demand_charge_eur_per_kw > 0.0:
        low_bound = max(0.0, global_peak - p_dis_max)
        if peak_target is not None:
            low_bound = max(low_bound, peak_target)
        high_bound = global_peak

        if low_bound < high_bound - 1e-9:

            def _target_feasible(candidate_kw: float) -> bool:
                for b_start, b_end in blocks:
                    b_slice = net_load[b_start:b_end]
                    if max(b_slice) <= candidate_kw + 1e-12:
                        continue
                    ok, _, _, _, _ = _try_peak_shave_block(
                        b_slice,
                        surplus_ren[b_start:b_end],
                        marg_price[b_start:b_end],
                        target_kw=candidate_kw,
                        soc_init=soc_init,
                        soc_reserve_min=soc_reserve_min,
                        soc_max=soc_max,
                        p_chg_max=p_chg_max,
                        p_dis_max=p_dis_max,
                        eta_chg=eta_chg,
                        eta_dis=eta_dis,
                        dt_hours=dt_hours,
                        soc_margin=soc_margin,
                    )
                    if not ok:
                        return False
                return True

            # Check exact low_bound first; binary search only if infeasible
            if _target_feasible(low_bound):
                hi = low_bound
            else:
                lo = low_bound
                hi = high_bound
                for _ in range(36):
                    mid = 0.5 * (lo + hi)
                    if _target_feasible(mid):
                        hi = mid
                    else:
                        lo = mid

            # Verify economic profitability unless user forced peak_shaving_target_kw
            if peak_target is not None:
                chosen_target = hi
            else:
                total_extra_energy_cost = 0.0
                total_deg_cost = 0.0
                for b_start, b_end in blocks:
                    b_slice = net_load[b_start:b_end]
                    if max(b_slice) <= hi + 1e-12:
                        continue
                    _, b_chg, b_dis, _, b_extra = _try_peak_shave_block(
                        b_slice,
                        surplus_ren[b_start:b_end],
                        marg_price[b_start:b_end],
                        target_kw=hi,
                        soc_init=soc_init,
                        soc_reserve_min=soc_reserve_min,
                        soc_max=soc_max,
                        p_chg_max=p_chg_max,
                        p_dis_max=p_dis_max,
                        eta_chg=eta_chg,
                        eta_dis=eta_dis,
                        dt_hours=dt_hours,
                        soc_margin=soc_margin,
                    )
                    total_extra_energy_cost += b_extra
                    total_deg_cost += math.fsum(b_dis) * dt_hours * cycle_deg
                peak_savings = demand_charge_eur_per_kw * (global_peak - hi)
                if peak_savings > total_extra_energy_cost + total_deg_cost + 1e-12:
                    chosen_target = hi

    p_chg_all = [0.0] * horizon
    p_dis_all = [0.0] * horizon
    peak_ceiling = (
        chosen_target
        if chosen_target is not None
        else (global_peak if demand_charge_eur_per_kw > 0.0 else None)
    )

    running_soc = soc_init
    for b_start, b_end in blocks:
        b_net = net_load[b_start:b_end]
        b_ren = surplus_ren[b_start:b_end]
        b_price = marg_price[b_start:b_end]
        b_len = b_end - b_start
        block_soc_start = max(soc_reserve_min, min(soc_max, running_soc))

        if chosen_target is not None and max(b_net) > chosen_target + 1e-12:
            _, b_chg, b_dis, b_soc, _ = _try_peak_shave_block(
                b_net,
                b_ren,
                b_price,
                target_kw=chosen_target,
                soc_init=block_soc_start,
                soc_reserve_min=soc_reserve_min,
                soc_max=soc_max,
                p_chg_max=p_chg_max,
                p_dis_max=p_dis_max,
                eta_chg=eta_chg,
                eta_dis=eta_dis,
                dt_hours=dt_hours,
                soc_margin=soc_margin,
            )
        else:
            b_chg = [0.0] * b_len
            b_dis = [0.0] * b_len
            b_soc = [block_soc_start] * (b_len + 1)

        _arbitrage_pass_block(
            b_net,
            b_ren,
            b_price,
            b_chg,
            b_dis,
            b_soc,
            soc_reserve_min=soc_reserve_min,
            soc_max=soc_max,
            p_chg_max=p_chg_max,
            p_dis_max=p_dis_max,
            eta_chg=eta_chg,
            eta_dis=eta_dis,
            dt_hours=dt_hours,
            cycle_deg=cycle_deg,
            peak_ceiling_kw=peak_ceiling,
            soc_margin=soc_margin,
        )

        for idx in range(b_len):
            p_chg_all[b_start + idx] = b_chg[idx]
            p_dis_all[b_start + idx] = b_dis[idx]
            running_soc = (
                running_soc
                + eta_chg * b_chg[idx] * dt_hours
                - (b_dis[idx] * dt_hours) / eta_dis
            )

    # Exact forward integration of SoC trajectory with sub-ULP boundary trimming
    # on power so exact battery conservation AND reserve bounds hold at all scales.
    soc_all: list[float] = [soc_init]
    cur_soc = soc_init
    for t in range(horizon):
        next_soc = (
            cur_soc
            + eta_chg * p_chg_all[t] * dt_hours
            - (p_dis_all[t] * dt_hours) / eta_dis
        )
        if next_soc < soc_reserve_min and p_dis_all[t] > 0.0:
            deficit = soc_reserve_min - next_soc
            if deficit <= soc_tol:
                trim_dis = min(p_dis_all[t], deficit * eta_dis / dt_hours)
                p_dis_all[t] -= trim_dis
                next_soc = (
                    cur_soc
                    + eta_chg * p_chg_all[t] * dt_hours
                    - (p_dis_all[t] * dt_hours) / eta_dis
                )
        elif next_soc > soc_max and p_chg_all[t] > 0.0:
            excess = next_soc - soc_max
            if excess <= soc_tol:
                trim_chg = min(p_chg_all[t], excess / (eta_chg * dt_hours))
                p_chg_all[t] -= trim_chg
                next_soc = (
                    cur_soc
                    + eta_chg * p_chg_all[t] * dt_hours
                    - (p_dis_all[t] * dt_hours) / eta_dis
                )
        cur_soc = next_soc
        soc_all.append(cur_soc)

    return (p_chg_all, p_dis_all, soc_all)


# ---------------------------------------------------------------------------
# Public API 2: Grid-Interactive Workload Shifting & N+1 UPS Simulation
# ---------------------------------------------------------------------------
def simulate_datacenter_flexibility(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate data center workload shifting, cooling/waste-heat physics, and N+1 UPS dispatch.

    Args:
        params: Input configuration dictionary containing:
            - ``base_it_kw`` (Sequence[float]): Non-deferrable IT load series in kW (>= 0).
            - ``ambient_temp_c`` (Sequence[float]): Outdoor temperature series in °C.
            - ``electricity_price_eur_per_kwh`` (Sequence[float]): Electricity price in
              EUR/kWh (negative prices allowed).
            - ``deferrable_workloads`` (Sequence[dict], optional): List of workload dicts
              with ``job_id``, ``release_step``, ``deadline_step``, ``energy_kwh``,
              and ``p_max_kw``.
            - ``workload_mode`` (str, optional): ``"flexible"`` (default) or ``"asap"``.
            - ``p_it_max_kw`` (float, optional): Aggregate IT rack ceiling in kW.
            - ``carbon_price_eur_per_kg`` (float, optional): Carbon price in EUR/kg CO2.
            - ``demand_charge_eur_per_kw`` (float, optional): Peak demand charge in EUR/kW.
            - ``heat_price_eur_per_kwh`` (float | Sequence[float], optional): District
              heating export revenue price in EUR/kWh_th.
            - ``ups`` (dict, optional): N+1 UPS battery parameters (``capacity_kwh``,
              ``p_charge_max_kw``, ``p_discharge_max_kw``, ``eta_charge``,
              ``eta_discharge``, ``soc_min_kwh``/``soc_min_fraction``,
              ``soc_max_kwh``/``soc_max_fraction``, ``soc_initial_kwh``,
              ``autonomy_minutes``, ``critical_it_kw``, ``peak_shaving_target_kw``,
              ``cycle_degradation_eur_per_kwh``).
            - All cooling, waste-heat, renewable, emission, water, and ``dt_hours``
              parameters accepted by :func:`compute_datacenter_kpis`.

    Returns:
        Dictionary containing ISO/IEC 30134 KPIs, workload scheduling results and SLA
        reconciliation, N+1 UPS dispatch and autonomy/energy reconciliation, grid load
        peaks, and operating/net economic metrics.
    """
    cfg_in = _require_dict(params, "params")
    if "base_it_kw" not in cfg_in:
        raise ValueError("'base_it_kw' is required.")
    if "ambient_temp_c" not in cfg_in:
        raise ValueError("'ambient_temp_c' is required.")
    if "electricity_price_eur_per_kwh" not in cfg_in:
        raise ValueError("'electricity_price_eur_per_kwh' is required.")

    base_it_kw = _require_float_sequence(
        cfg_in["base_it_kw"], "base_it_kw", min_value=0.0
    )
    horizon = len(base_it_kw)
    ambient_temp_c = _require_float_sequence(
        cfg_in["ambient_temp_c"],
        "ambient_temp_c",
        expected_len=horizon,
        min_value=_ABSOLUTE_ZERO_C,
        strict_min=True,
    )
    elec_price = _require_float_sequence(
        cfg_in["electricity_price_eur_per_kwh"],
        "electricity_price_eur_per_kwh",
        expected_len=horizon,
    )

    workload_mode = cfg_in.get("workload_mode", "flexible")
    if workload_mode not in ("flexible", "asap"):
        raise ValueError(
            f"'workload_mode' must be 'flexible' or 'asap', got {workload_mode!r}."
        )

    thermal_cfg = _parse_cooling_and_thermal_config(cfg_in)
    dt_hours: float = thermal_cfg["dt_hours"]

    carbon_price = _require_finite_float(
        cfg_in.get("carbon_price_eur_per_kg", 0.0),
        "carbon_price_eur_per_kg",
        min_value=0.0,
    )
    demand_charge = _require_finite_float(
        cfg_in.get("demand_charge_eur_per_kw", 0.0),
        "demand_charge_eur_per_kw",
        min_value=0.0,
    )
    heat_price_series = _resolve_scalar_or_series(
        cfg_in.get("heat_price_eur_per_kwh", 0.0),
        "heat_price_eur_per_kwh",
        horizon,
        min_value=0.0,
    )
    renewable_kw = (
        [0.0] * horizon
        if cfg_in.get("renewable_kw") is None
        else _require_float_sequence(
            cfg_in["renewable_kw"],
            "renewable_kw",
            expected_len=horizon,
            min_value=0.0,
        )
    )
    grid_ef_series = _resolve_scalar_or_series(
        cfg_in.get(
            "grid_emission_factor_kg_per_kwh",
            _DEFAULT_GRID_EMISSION_FACTOR_KG_PER_KWH,
        ),
        "grid_emission_factor_kg_per_kwh",
        horizon,
        min_value=0.0,
    )

    jobs = _parse_deferrable_workloads(
        cfg_in.get("deferrable_workloads"), horizon, dt_hours
    )

    max_base_it = max(base_it_kw)
    if cfg_in.get("p_it_max_kw") is not None:
        p_it_max_kw = _require_finite_float(
            cfg_in["p_it_max_kw"], "p_it_max_kw", min_value=0.0
        )
        if p_it_max_kw < max_base_it - 1e-12:
            raise ValueError(
                f"'p_it_max_kw' ({p_it_max_kw}) must be >= max(base_it_kw) "
                f"({max_base_it})."
            )
    else:
        p_it_max_kw = max_base_it + math.fsum(float(j["p_max_kw"]) for j in jobs)

    # Precompute ambient-dependent marginal PUE and marginal IT cost per timestep
    hp_cop: float | None = thermal_cfg["hp_cop"]
    hp_elec_per_kw_cap = (
        (1.0 / (hp_cop - 1.0))
        if (thermal_cfg["hp_boost_active"] and hp_cop is not None)
        else 0.0
    )
    capture_frac: float = thermal_cfg["capture_fraction"]
    eta_ups_path: float = thermal_cfg["eta_ups_path"]
    aux_load_kw: float = thermal_cfg["aux_load_kw"]
    grid_ren_share: float = thermal_cfg["grid_renewable_share"]

    pue_marginal: list[float] = []
    marg_elec_carbon_price: list[float] = []
    grid_marg_cost_per_kwh_it: list[float] = []
    surplus_ren_it_kw: list[float] = []

    for t in range(horizon):
        cop = _compute_ambient_cooling_cop(
            ambient_temp_c[t],
            t_free_cooling_c=thermal_cfg["t_free_cooling_c"],
            t_mechanical_c=thermal_cfg["t_mechanical_c"],
            cop_free_cooling=thermal_cfg["cop_free_cooling"],
            cop_mechanical=thermal_cfg["cop_mechanical"],
            cop_min=thermal_cfg["cop_min"],
            chiller_deg=thermal_cfg["chiller_temp_degradation_per_c"],
        )
        pue_m = (1.0 / eta_ups_path) + (1.0 / cop) + (capture_frac * hp_elec_per_kw_cap)
        pue_marginal.append(pue_m)
        m_price = elec_price[t] + carbon_price * grid_ef_series[t] * (
            1.0 - grid_ren_share
        )
        marg_elec_carbon_price.append(m_price)
        grid_marg_cost_per_kwh_it.append(m_price * pue_m)

        base_dc_load = base_it_kw[t] * pue_m + aux_load_kw
        surplus_ren_kw = max(0.0, renewable_kw[t] - base_dc_load)
        surplus_ren_it_kw.append(surplus_ren_kw / pue_m)

    (
        p_it_def_kw,
        job_schedules,
        def_req_kwh,
        def_sched_kwh,
        def_reconciled,
        all_slas_met,
    ) = _schedule_deferrable_workloads(
        jobs,
        base_it_kw,
        p_it_max_kw,
        dt_hours,
        grid_marg_cost_per_kwh_it,
        surplus_ren_it_kw,
        workload_mode,
    )

    p_it_total_kw = [base_it_kw[t] + p_it_def_kw[t] for t in range(horizon)]
    if math.fsum(p_it_total_kw) * dt_hours <= 0.0:
        raise ValueError(
            "Total IT energy (base + deferrable) must be strictly positive."
        )
    peak_it_kw = max(p_it_total_kw)

    # Compute facility electrical load before UPS battery dispatch
    kpi_pre_params = dict(cfg_in)
    kpi_pre_params["it_load_kw"] = p_it_total_kw
    kpi_pre_params["ups_charge_kw"] = None
    kpi_pre_params["ups_discharge_kw"] = None
    pre_kpis = compute_datacenter_kpis(kpi_pre_params)
    p_dc_load_kw: list[float] = pre_kpis["p_dc_load_kw_series"]

    # Parse & dispatch N+1 UPS battery
    ups_cfg = _parse_ups_config(cfg_in.get("ups"), peak_it_kw)
    p_ups_chg_kw, p_ups_dis_kw, soc_series = _dispatch_ups_battery(
        p_dc_load_kw,
        renewable_kw,
        marg_elec_carbon_price,
        ups_cfg,
        dt_hours=dt_hours,
        demand_charge_eur_per_kw=demand_charge,
    )

    # Final ISO/IEC 30134 KPIs including UPS battery flows
    kpi_final_params = dict(cfg_in)
    kpi_final_params["it_load_kw"] = p_it_total_kw
    kpi_final_params["ups_charge_kw"] = p_ups_chg_kw
    kpi_final_params["ups_discharge_kw"] = p_ups_dis_kw
    if ups_cfg["enabled"]:
        kpi_final_params["ups_eta_charge"] = ups_cfg["eta_charge"]
        kpi_final_params["ups_eta_discharge"] = ups_cfg["eta_discharge"]
    kpis = compute_datacenter_kpis(kpi_final_params)

    # UPS reconciliation & autonomy reserve verification
    e_ups_chg_kwh = math.fsum(p_ups_chg_kw) * dt_hours
    e_ups_dis_kwh = math.fsum(p_ups_dis_kw) * dt_hours

    if ups_cfg["enabled"]:
        soc_reserve_min_kwh: float = ups_cfg["soc_reserve_min_kwh"]
        autonomy_energy_kwh: float = ups_cfg["autonomy_energy_kwh"]
        critical_it_kw: float = ups_cfg["critical_it_kw"]
        soc_init_kwh: float = soc_series[0]
        soc_final_kwh: float = soc_series[-1]
        soc_min_obs = min(soc_series)
        soc_max_obs = max(soc_series)

        soc_tol = max(1e-12, 1e-9 * max(float(ups_cfg["capacity_kwh"]), 1.0))
        autonomy_respected = all(
            s >= soc_reserve_min_kwh - soc_tol for s in soc_series
        ) and all(s <= ups_cfg["soc_max_kwh"] + soc_tol for s in soc_series)

        soc_delta_actual = soc_final_kwh - soc_init_kwh
        soc_delta_expected = (
            ups_cfg["eta_charge"] * e_ups_chg_kwh
            - e_ups_dis_kwh / ups_cfg["eta_discharge"]
        )
        batt_scale = max(
            float(ups_cfg["capacity_kwh"]), e_ups_chg_kwh, e_ups_dis_kwh, 1.0
        )
        batt_soc_ok = _is_close(soc_delta_actual, soc_delta_expected, scale=batt_scale)
        meter_balance_ok = _is_close(
            float(kpis["e_meter_kwh"]) + (soc_init_kwh - soc_final_kwh),
            float(kpis["e_total_kwh"]),
            scale=max(float(kpis["e_total_kwh"]), 1.0),
        )
        energy_reconciled = batt_soc_ok and meter_balance_ok
        cycle_deg_rate = float(ups_cfg["cycle_degradation_eur_per_kwh"])
    else:
        soc_reserve_min_kwh = 0.0
        autonomy_energy_kwh = 0.0
        critical_it_kw = peak_it_kw
        soc_init_kwh = 0.0
        soc_final_kwh = 0.0
        soc_min_obs = 0.0
        soc_max_obs = 0.0
        autonomy_respected = True
        energy_reconciled = _is_close(
            float(kpis["e_meter_kwh"]),
            float(kpis["e_total_kwh"]),
            scale=max(float(kpis["e_total_kwh"]), 1.0),
        )
        cycle_deg_rate = 0.0

    # Grid import series & economic accounting
    p_grid_import_series: list[float] = []
    elec_cost_steps: list[float] = []
    carbon_cost_steps: list[float] = []
    heat_rev_steps: list[float] = []
    q_reused_series: list[float] = kpis["q_reused_dh_kw_series"]

    for t in range(horizon):
        p_meter = max(0.0, p_dc_load_kw[t] + p_ups_chg_kw[t] - p_ups_dis_kw[t])
        p_grid_imp = max(0.0, p_meter - renewable_kw[t])
        p_grid_import_series.append(p_grid_imp)
        e_grid_imp = p_grid_imp * dt_hours
        elec_cost_steps.append(e_grid_imp * elec_price[t])
        carbon_cost_steps.append(
            e_grid_imp * (1.0 - grid_ren_share) * grid_ef_series[t] * carbon_price
        )
        heat_rev_steps.append(q_reused_series[t] * dt_hours * heat_price_series[t])

    peak_grid_import_kw = max(p_grid_import_series)
    electricity_cost_eur = math.fsum(elec_cost_steps)
    carbon_cost_eur = math.fsum(carbon_cost_steps)
    demand_charge_cost_eur = peak_grid_import_kw * demand_charge
    degradation_cost_eur = e_ups_dis_kwh * cycle_deg_rate
    total_operating_cost_eur = math.fsum(
        [
            electricity_cost_eur,
            carbon_cost_eur,
            demand_charge_cost_eur,
            degradation_cost_eur,
        ]
    )
    waste_heat_revenue_eur = math.fsum(heat_rev_steps)
    net_cost_eur = total_operating_cost_eur - waste_heat_revenue_eur

    return {
        "workload_mode": workload_mode,
        "kpis": kpis,
        "pue": kpis["pue"],
        "ref": kpis["ref"],
        "erf": kpis["erf"],
        "cue_kg_per_kwh": kpis["cue_kg_per_kwh"],
        "wue_l_per_kwh": kpis["wue_l_per_kwh"],
        "thermal_reconciled": kpis["thermal_reconciled"],
        "electrical_reconciled": kpis["electrical_reconciled"],
        "p_it_base_kw_series": base_it_kw,
        "p_it_deferrable_kw_series": p_it_def_kw,
        "p_it_total_kw_series": p_it_total_kw,
        "job_schedules": job_schedules,
        "deferrable_requested_kwh": def_req_kwh,
        "deferrable_scheduled_kwh": def_sched_kwh,
        "deferrable_energy_reconciled": def_reconciled,
        "all_slas_met": all_slas_met,
        "ups_enabled": bool(ups_cfg["enabled"]),
        "soc_reserve_min_kwh": soc_reserve_min_kwh,
        "autonomy_energy_kwh": autonomy_energy_kwh,
        "critical_it_kw": critical_it_kw,
        "soc_initial_kwh": soc_init_kwh,
        "soc_final_kwh": soc_final_kwh,
        "soc_min_observed_kwh": soc_min_obs,
        "soc_max_observed_kwh": soc_max_obs,
        "soc_kwh_series": soc_series,
        "p_ups_charge_kw_series": p_ups_chg_kw,
        "p_ups_discharge_kw_series": p_ups_dis_kw,
        "e_ups_charged_kwh": e_ups_chg_kwh,
        "e_ups_discharged_kwh": e_ups_dis_kwh,
        "e_ups_battery_loss_kwh": kpis["e_ups_battery_loss_kwh"],
        "autonomy_reserve_respected": autonomy_respected,
        "energy_reconciled": energy_reconciled,
        "p_grid_import_kw_series": p_grid_import_series,
        "peak_grid_import_kw": peak_grid_import_kw,
        "peak_it_kw": peak_it_kw,
        "electricity_cost_eur": electricity_cost_eur,
        "carbon_cost_eur": carbon_cost_eur,
        "demand_charge_cost_eur": demand_charge_cost_eur,
        "degradation_cost_eur": degradation_cost_eur,
        "total_operating_cost_eur": total_operating_cost_eur,
        "waste_heat_revenue_eur": waste_heat_revenue_eur,
        "net_cost_eur": net_cost_eur,
    }


# ---------------------------------------------------------------------------
# Public API 3: Flexible vs Baseline Comparative Evaluation
# ---------------------------------------------------------------------------
def evaluate_datacenter_flexibility(params: dict[str, Any]) -> dict[str, Any]:
    """Compare flexible data center operation against an unshifted baseline.

    Baseline runs deferrable workloads ASAP, disables UPS battery flexibility
    (UPS held strictly in standby), and disables waste-heat recovery. Flexible
    operation enables optimal workload shifting, N+1 UPS peak shaving/arbitrage
    (when configured), and waste-heat recovery (unless explicitly disabled).

    Args:
        params: Input configuration dictionary accepted by
            :func:`simulate_datacenter_flexibility`.

    Returns:
        Dictionary containing ``baseline`` and ``flexible`` simulation outputs,
        economic and environmental savings (``cost_savings_eur``,
        ``peak_reduction_kw``, ``co2_reduction_kg``, ``waste_heat_revenue_eur``,
        ``net_flexibility_value_eur``), ISO/IEC 30134 ``kpi_deltas``, and
        ``all_reconciled``.
    """
    cfg_in = _require_dict(params, "params")

    baseline_params = dict(cfg_in)
    baseline_params["workload_mode"] = "asap"
    baseline_params["ups"] = None
    baseline_params["enable_waste_heat_recovery"] = False

    flexible_params = dict(cfg_in)
    flexible_params["workload_mode"] = "flexible"
    if "enable_waste_heat_recovery" not in flexible_params:
        flexible_params["enable_waste_heat_recovery"] = True

    baseline = simulate_datacenter_flexibility(baseline_params)
    flexible = simulate_datacenter_flexibility(flexible_params)

    elec_savings = float(baseline["electricity_cost_eur"]) - float(
        flexible["electricity_cost_eur"]
    )
    carbon_savings = float(baseline["carbon_cost_eur"]) - float(
        flexible["carbon_cost_eur"]
    )
    demand_savings = float(baseline["demand_charge_cost_eur"]) - float(
        flexible["demand_charge_cost_eur"]
    )
    cost_savings = float(baseline["total_operating_cost_eur"]) - float(
        flexible["total_operating_cost_eur"]
    )
    waste_heat_revenue = float(flexible["waste_heat_revenue_eur"]) - float(
        baseline["waste_heat_revenue_eur"]
    )
    net_flex_value = float(baseline["net_cost_eur"]) - float(flexible["net_cost_eur"])

    base_peak = float(baseline["peak_grid_import_kw"])
    flex_peak = float(flexible["peak_grid_import_kw"])
    peak_reduction_kw = base_peak - flex_peak
    peak_reduction_pct = (
        (100.0 * peak_reduction_kw / base_peak) if base_peak > 0.0 else 0.0
    )

    base_co2 = float(baseline["kpis"]["total_co2_kg"])
    flex_co2 = float(flexible["kpis"]["total_co2_kg"])
    co2_reduction_kg = base_co2 - flex_co2
    co2_reduction_pct = (100.0 * co2_reduction_kg / base_co2) if base_co2 > 0.0 else 0.0

    water_reduction_liters = float(baseline["kpis"]["total_water_liters"]) - float(
        flexible["kpis"]["total_water_liters"]
    )

    base_kpis = baseline["kpis"]
    flex_kpis = flexible["kpis"]
    kpi_deltas = {
        "pue_delta": float(flex_kpis["pue"]) - float(base_kpis["pue"]),
        "pue_excluding_hp_delta": (
            float(flex_kpis["pue_excluding_hp"]) - float(base_kpis["pue_excluding_hp"])
        ),
        "ref_delta": float(flex_kpis["ref"]) - float(base_kpis["ref"]),
        "erf_delta": float(flex_kpis["erf"]) - float(base_kpis["erf"]),
        "cue_delta_kg_per_kwh": (
            float(flex_kpis["cue_kg_per_kwh"]) - float(base_kpis["cue_kg_per_kwh"])
        ),
        "wue_delta_l_per_kwh": (
            float(flex_kpis["wue_l_per_kwh"]) - float(base_kpis["wue_l_per_kwh"])
        ),
    }

    reconcile_flags = (
        "thermal_reconciled",
        "electrical_reconciled",
        "deferrable_energy_reconciled",
        "all_slas_met",
        "autonomy_reserve_respected",
        "energy_reconciled",
    )
    all_reconciled = all(
        bool(baseline[flag]) and bool(flexible[flag]) for flag in reconcile_flags
    )

    return {
        "baseline": baseline,
        "flexible": flexible,
        "electricity_cost_savings_eur": elec_savings,
        "carbon_cost_savings_eur": carbon_savings,
        "demand_charge_savings_eur": demand_savings,
        "cost_savings_eur": cost_savings,
        "waste_heat_revenue_eur": waste_heat_revenue,
        "net_flexibility_value_eur": net_flex_value,
        "peak_reduction_kw": peak_reduction_kw,
        "peak_reduction_pct": peak_reduction_pct,
        "co2_reduction_kg": co2_reduction_kg,
        "co2_reduction_pct": co2_reduction_pct,
        "water_reduction_liters": water_reduction_liters,
        "kpi_deltas": kpi_deltas,
        "all_reconciled": all_reconciled,
    }
