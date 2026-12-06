"""ISO 13790:2008 Annex C (5R1C) building thermal envelope dynamics and EN 16798-1 flexibility engine.

Pure, deterministic calculation module grounded in:
- ISO 13790:2008 §7.2.2.2, Table 12, and Annex C (§C.2–C.4.2): simplified hourly
  5-resistance, 1-capacitance (5R1C) Crank-Nicolson building thermal network.
- EN 16798-1:2019: indoor operative temperature comfort categories (I–IV),
  discomfort degree-hours (K·h), upward pre-heating thermal storage, and
  downward coasting / load-shedding flexibility.

Strict purity constraints:
- Python standard library only (no DB, ORM, FastAPI, Pydantic, numpy, or I/O).
- Public API accepts plain ``dict[str, Any]`` and returns plain ``dict[str, Any]``.
- All energy accumulations use ``math.fsum`` and conservation checks use scaled
  ``math.isclose`` for exact 8,760-step annual energy reconciliation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

# ---------------------------------------------------------------------------
# ISO 13790:2008 & EN 16798-1 physical constants
# ---------------------------------------------------------------------------
_DEFAULT_H_IS_W_PER_M2K: float = 3.45  # ISO 13790 §C.2 air-to-surface [W/(m^2*K)]
_DEFAULT_H_MS_W_PER_M2K: float = 9.1  # ISO 13790 §C.2 mass-to-surface [W/(m^2*K)]
_DEFAULT_A_TOT_FACTOR: float = 4.5  # ISO 13790 §7.2.2.2 A_tot / A_f [-]
_AIR_VOLUMETRIC_HEAT_CAP_J_PER_M3K: float = 1200.0  # rho * c_p [J/(m^3*K)]
_JOULES_PER_KWH: float = 3_600_000.0
_SECONDS_PER_HOUR: float = 3600.0
_DEFAULT_DT_SECONDS: float = 3600.0
_DEFAULT_HORIZON_STEPS: int = 24

# ISO 13790:2008 Table 12: (c_m [J/(m^2*K)], A_m / A_f [-])
_ISO13790_CONSTRUCTION_CLASSES: dict[str, tuple[float, float]] = {
    "very_light": (80_000.0, 2.5),
    "light": (110_000.0, 2.5),
    "medium": (165_000.0, 2.5),
    "heavy": (260_000.0, 3.0),
    "very_heavy": (370_000.0, 3.5),
}

# EN 16798-1:2019 operative temperature comfort categories: (t_min_c, t_max_c)
_EN16798_COMFORT_CATEGORIES: dict[str, tuple[float, float]] = {
    "I": (21.0, 25.5),
    "II": (20.0, 26.0),
    "III": (18.0, 27.0),
    "IV": (17.0, 28.0),
}

_VALID_SIM_MODES: frozenset[str] = frozenset(
    {"free_float", "setpoint_control", "explicit_dispatch"}
)
_VALID_CONTROL_NODES: frozenset[str] = frozenset({"operative", "air"})

_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12
_COMFORT_EPS_C: float = 1e-12
_COMFORT_VIOLATION_EPS_C: float = 1e-9


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_dict(value: Any, name: str) -> dict[str, Any]:
    """Ensure ``value`` is a plain dict."""
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict.")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate a finite numeric scalar, rejecting bools, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite real number (bools rejected).")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (got {value!r}).")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"'{name}' must be strictly positive (got {result}).")
    if min_value is not None and result < min_value:
        raise ValueError(f"'{name}' must be >= {min_value} (got {result}).")
    return result


def _require_positive_int(value: Any, name: str) -> int:
    """Validate a strictly positive integer, rejecting bools."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be a positive integer (bools rejected).")
    if value <= 0:
        raise ValueError(f"'{name}' must be >= 1 (got {value}).")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a bool.")
    return value


def _is_sequence_not_str(value: Any) -> bool:
    """Return True if ``value`` is a non-string, non-bytes Sequence."""
    return isinstance(value, Sequence) and not isinstance(
        value, (str, bytes, bytearray)
    )


def _require_float_sequence(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
) -> list[float]:
    """Validate a non-empty sequence of finite real numbers."""
    if not _is_sequence_not_str(value):
        raise ValueError(f"'{name}' must be a non-empty sequence of finite numbers.")
    seq = list(value)
    if not seq:
        raise ValueError(f"'{name}' must not be empty.")
    if expected_len is not None and len(seq) != expected_len:
        raise ValueError(
            f"'{name}' length ({len(seq)}) must match expected length ({expected_len})."
        )
    return [
        _require_finite_float(item, f"{name}[{idx}]", min_value=min_value)
        for idx, item in enumerate(seq)
    ]


def _resolve_series(
    value: Any,
    name: str,
    length: int,
    *,
    default: float | None = None,
    min_value: float | None = None,
) -> list[float]:
    """Resolve a scalar, sequence, or default value into a float list of ``length``."""
    if value is None:
        if default is None:
            raise ValueError(f"'{name}' is required.")
        return [default] * length
    if _is_sequence_not_str(value):
        return _require_float_sequence(
            value, name, expected_len=length, min_value=min_value
        )
    scalar = _require_finite_float(value, name, min_value=min_value)
    return [scalar] * length


def _resolve_comfort_bounds(
    payload: dict[str, Any],
    *,
    min_key: str,
    max_key: str,
    fallback_min: float,
    fallback_max: float,
) -> tuple[float, float]:
    """Resolve EN 16798-1 comfort bounds from category or explicit overrides."""
    base_min = fallback_min
    base_max = fallback_max
    if "comfort_category" in payload and payload["comfort_category"] is not None:
        category = payload["comfort_category"]
        if not isinstance(category, str) or category not in _EN16798_COMFORT_CATEGORIES:
            valid = ", ".join(sorted(_EN16798_COMFORT_CATEGORIES))
            raise ValueError(
                f"'comfort_category' must be one of ({valid}), got {category!r}."
            )
        base_min, base_max = _EN16798_COMFORT_CATEGORIES[category]

    t_min = (
        _require_finite_float(payload[min_key], min_key)
        if payload.get(min_key) is not None
        else base_min
    )
    t_max = (
        _require_finite_float(payload[max_key], max_key)
        if payload.get(max_key) is not None
        else base_max
    )
    if t_min > t_max:
        raise ValueError(
            f"Inverted comfort bounds: '{min_key}' ({t_min}) must be <= '{max_key}' ({t_max})."
        )
    return t_min, t_max


def _is_energy_reconciled(
    delta_mass_kwh: float,
    effective_gains_kwh: float,
    hvac_net_kwh: float,
    envelope_loss_kwh: float,
) -> tuple[float, bool]:
    """Check discrete energy conservation with scaled tolerance."""
    rhs = math.fsum([effective_gains_kwh, hvac_net_kwh, -envelope_loss_kwh])
    residual = delta_mass_kwh - rhs
    scale = max(
        1.0,
        abs(delta_mass_kwh),
        abs(effective_gains_kwh),
        abs(hvac_net_kwh),
        abs(envelope_loss_kwh),
    )
    reconciled = math.isclose(
        delta_mass_kwh,
        rhs,
        rel_tol=_REL_TOL,
        abs_tol=_ABS_TOL * scale,
    )
    return residual, reconciled


# ---------------------------------------------------------------------------
# Internal physics core (validated float inputs)
# ---------------------------------------------------------------------------
def _extract_params(raw_params: Any) -> dict[str, Any]:
    """Return validated 5R1C parameter dict, building it if raw geometry is given."""
    params_dict = _require_dict(raw_params, "params")
    required_keys = (
        "c_m_j_per_k",
        "a_m_m2",
        "a_tot_m2",
        "h_ms_w_per_m2k",
        "h_tr_is_w_per_k",
        "h_tr_ms_w_per_k",
        "h_tr_em_w_per_k",
        "h_tr_w_w_per_k",
        "h_ve_w_per_k",
        "h_tr_1_w_per_k",
        "h_tr_2_w_per_k",
        "h_tr_3_w_per_k",
        "gain_split_mass_fraction",
        "gain_split_surface_fraction",
        "gain_split_window_loss_fraction",
    )
    if all(key in params_dict for key in required_keys):
        # Validate numeric invariants in case caller passed a hand-crafted dict.
        c_m = _require_finite_float(
            params_dict["c_m_j_per_k"], "params.c_m_j_per_k", strictly_positive=True
        )
        a_m = _require_finite_float(
            params_dict["a_m_m2"], "params.a_m_m2", strictly_positive=True
        )
        a_tot = _require_finite_float(
            params_dict["a_tot_m2"], "params.a_tot_m2", strictly_positive=True
        )
        h_tr_is = _require_finite_float(
            params_dict["h_tr_is_w_per_k"],
            "params.h_tr_is_w_per_k",
            strictly_positive=True,
        )
        h_tr_ms = _require_finite_float(
            params_dict["h_tr_ms_w_per_k"],
            "params.h_tr_ms_w_per_k",
            strictly_positive=True,
        )
        h_tr_em = _require_finite_float(
            params_dict["h_tr_em_w_per_k"],
            "params.h_tr_em_w_per_k",
            strictly_positive=True,
        )
        h_tr_w = _require_finite_float(
            params_dict["h_tr_w_w_per_k"], "params.h_tr_w_w_per_k", min_value=0.0
        )
        h_ve = _require_finite_float(
            params_dict["h_ve_w_per_k"], "params.h_ve_w_per_k", min_value=0.0
        )
        h_tr_1 = _require_finite_float(
            params_dict["h_tr_1_w_per_k"], "params.h_tr_1_w_per_k", min_value=0.0
        )
        h_tr_2 = _require_finite_float(
            params_dict["h_tr_2_w_per_k"], "params.h_tr_2_w_per_k", min_value=0.0
        )
        h_tr_3 = _require_finite_float(
            params_dict["h_tr_3_w_per_k"], "params.h_tr_3_w_per_k", min_value=0.0
        )
        f_m = _require_finite_float(
            params_dict["gain_split_mass_fraction"],
            "params.gain_split_mass_fraction",
            min_value=0.0,
        )
        f_st = _require_finite_float(
            params_dict["gain_split_surface_fraction"],
            "params.gain_split_surface_fraction",
            min_value=0.0,
        )
        f_wloss = _require_finite_float(
            params_dict["gain_split_window_loss_fraction"],
            "params.gain_split_window_loss_fraction",
            min_value=0.0,
        )
        return {
            **params_dict,
            "c_m_j_per_k": c_m,
            "a_m_m2": a_m,
            "a_tot_m2": a_tot,
            "h_tr_is_w_per_k": h_tr_is,
            "h_tr_ms_w_per_k": h_tr_ms,
            "h_tr_em_w_per_k": h_tr_em,
            "h_tr_w_w_per_k": h_tr_w,
            "h_ve_w_per_k": h_ve,
            "h_tr_1_w_per_k": h_tr_1,
            "h_tr_2_w_per_k": h_tr_2,
            "h_tr_3_w_per_k": h_tr_3,
            "gain_split_mass_fraction": f_m,
            "gain_split_surface_fraction": f_st,
            "gain_split_window_loss_fraction": f_wloss,
        }
    return build_5r1c_parameters(params_dict)


def _split_heat_gains(
    phi_int_w: float,
    phi_sol_w: float,
    f_mass: float,
    f_surface: float,
    f_window_loss: float,
) -> tuple[float, float, float, float]:
    """Compute ISO 13790 §C.2 heat-gain distribution (Phi_ia, Phi_st, Phi_m, loss)."""
    phi_ia = 0.5 * phi_int_w
    rad_gains = 0.5 * phi_int_w + phi_sol_w
    phi_m = f_mass * rad_gains
    phi_st = f_surface * rad_gains
    window_gain_loss = f_window_loss * rad_gains
    return phi_ia, phi_st, phi_m, window_gain_loss


def _solve_surface_and_air(
    t_m_ref_c: float,
    t_out_c: float,
    t_sup_c: float,
    phi_ia_w: float,
    phi_st_w: float,
    phi_hc_w: float,
    h_tr_is: float,
    h_tr_ms: float,
    h_tr_w: float,
    h_ve: float,
    h_tr_1: float,
    h_tr_2: float,
) -> tuple[float, float, float]:
    """Solve algebraic surface, air, and operative temperatures for a given mass temp."""
    alpha_s = h_tr_is / (h_ve + h_tr_is)
    phi_s_eff = (
        phi_st_w + h_tr_w * t_out_c + h_tr_1 * t_sup_c + alpha_s * (phi_ia_w + phi_hc_w)
    )
    t_s = (h_tr_ms * t_m_ref_c + phi_s_eff) / (h_tr_ms + h_tr_2)
    t_air = (h_tr_is * t_s + h_ve * t_sup_c + phi_ia_w + phi_hc_w) / (h_tr_is + h_ve)
    t_op = 0.3 * t_air + 0.7 * t_s
    return t_s, t_air, t_op


def _compute_hvac_sensitivities(
    c_m: float,
    h_tr_is: float,
    h_tr_ms: float,
    h_tr_em: float,
    h_ve: float,
    h_tr_2: float,
    h_tr_3: float,
    dt_seconds: float,
) -> tuple[float, float]:
    """Return exact linear sensitivities (dT_op/dPhi_hc, dT_air/dPhi_hc) [K/W]."""
    alpha_s = h_tr_is / (h_ve + h_tr_is)
    alpha_m = (h_tr_ms / (h_tr_ms + h_tr_2)) * alpha_s
    denom_m = (c_m / dt_seconds) + 0.5 * (h_tr_3 + h_tr_em)
    d_tm_avg = 0.5 * alpha_m / denom_m
    d_ts = (h_tr_ms * d_tm_avg + alpha_s) / (h_tr_ms + h_tr_2)
    d_tair = (h_tr_is * d_ts + 1.0) / (h_tr_is + h_ve)
    d_top = 0.3 * d_tair + 0.7 * d_ts
    return d_top, d_tair


def _step_core(
    t_m_prev_c: float,
    t_out_c: float,
    t_sup_c: float,
    phi_int_w: float,
    phi_sol_w: float,
    phi_hc_w: float,
    dt_seconds: float,
    c_m: float,
    h_tr_is: float,
    h_tr_ms: float,
    h_tr_em: float,
    h_tr_w: float,
    h_ve: float,
    h_tr_1: float,
    h_tr_2: float,
    h_tr_3: float,
    f_mass: float,
    f_surface: float,
    f_window_loss: float,
) -> dict[str, float]:
    """Execute one ISO 13790 §C.3 Crank-Nicolson 5R1C thermal network step."""
    phi_ia, phi_st, phi_m, window_gain_loss = _split_heat_gains(
        phi_int_w, phi_sol_w, f_mass, f_surface, f_window_loss
    )

    # Algebraically reduced ISO 13790 Eq. C.5 (singularity-free when H_ve=0 or H_tr_2=0):
    #   H_tr_1 / H_ve == H_tr_is / (H_ve + H_tr_is)
    #   H_tr_3 / H_tr_2 == H_tr_ms / (H_tr_ms + H_tr_2)
    alpha_s = h_tr_is / (h_ve + h_tr_is)
    phi_s_eff = (
        phi_st + h_tr_w * t_out_c + h_tr_1 * t_sup_c + alpha_s * (phi_ia + phi_hc_w)
    )
    phi_m_tot = phi_m + h_tr_em * t_out_c + (h_tr_ms / (h_tr_ms + h_tr_2)) * phi_s_eff

    # ISO 13790 Eq. C.4 (generalized for arbitrary dt_seconds)
    c_over_dt = c_m / dt_seconds
    half_h_m = 0.5 * (h_tr_3 + h_tr_em)
    t_m_next = (t_m_prev_c * (c_over_dt - half_h_m) + phi_m_tot) / (
        c_over_dt + half_h_m
    )

    # ISO 13790 Eq. C.9–C.12
    t_m_avg = 0.5 * (t_m_prev_c + t_m_next)
    t_s = (h_tr_ms * t_m_avg + phi_s_eff) / (h_tr_ms + h_tr_2)
    t_air = (h_tr_is * t_s + h_ve * t_sup_c + phi_ia + phi_hc_w) / (h_tr_is + h_ve)
    t_op = 0.3 * t_air + 0.7 * t_s

    # Exact discrete heat losses across boundary conductances [W]
    ventilation_loss_w = h_ve * (t_air - t_sup_c)
    window_loss_w = h_tr_w * (t_s - t_out_c)
    opaque_loss_w = h_tr_em * (t_m_avg - t_out_c)
    envelope_loss_w = math.fsum([ventilation_loss_w, window_loss_w, opaque_loss_w])

    effective_gains_w = math.fsum([phi_ia, phi_st, phi_m])

    return {
        "t_m_prev_c": t_m_prev_c,
        "t_m_next_c": t_m_next,
        "t_m_avg_c": t_m_avg,
        "t_s_c": t_s,
        "t_air_c": t_air,
        "t_op_c": t_op,
        "phi_ia_w": phi_ia,
        "phi_st_w": phi_st,
        "phi_m_w": phi_m,
        "window_gain_loss_w": window_gain_loss,
        "effective_gains_w": effective_gains_w,
        "phi_m_tot_w": phi_m_tot,
        "phi_hc_w": phi_hc_w,
        "ventilation_loss_w": ventilation_loss_w,
        "window_loss_w": window_loss_w,
        "opaque_loss_w": opaque_loss_w,
        "envelope_loss_w": envelope_loss_w,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def build_5r1c_parameters(payload: dict[str, Any]) -> dict[str, Any]:
    """Build ISO 13790:2008 §C.2 5R1C thermal network parameters.

    Args:
        payload: Building specification dict with:
            - ``floor_area_m2`` (float > 0, required unless ``c_m_j_per_k``,
              ``a_m_m2``, and ``a_tot_m2`` are all provided explicitly).
            - ``construction_class`` (str, optional, default ``"medium"``):
              one of ``very_light``, ``light``, ``medium``, ``heavy``, ``very_heavy``.
            - ``c_m_j_per_k`` (float > 0, optional): explicit thermal capacitance [J/K].
            - ``a_m_m2`` (float > 0, optional): explicit effective mass area [m^2].
            - ``a_tot_m2`` (float > 0, optional): explicit internal surface area [m^2].
            - ``h_is_w_per_m2k`` (float > 0, optional, default 3.45) [W/(m^2*K)].
            - ``h_ms_w_per_m2k`` (float > 0, optional, default 9.1) [W/(m^2*K)].
            - ``h_tr_op_w_per_k`` (float > 0, or ``u_opaque_w_per_m2k`` and
              ``a_opaque_m2``): opaque envelope conductance [W/K]; must satisfy
              ``h_tr_op_w_per_k < h_tr_ms_w_per_k``.
            - ``h_tr_w_w_per_k`` (float >= 0, optional, default 0.0; or
              ``u_window_w_per_m2k`` and ``a_window_m2``): glazed conductance [W/K].
            - ``h_ve_w_per_k`` (float >= 0, optional, default 0.0; or ``ach`` and
              ``volume_m3``): ventilation conductance [W/K].

    Returns:
        Dictionary of validated ISO 13790 5R1C network conductances, thermal
        capacitance, time constant, and gain-split fractions.
    """
    data = _require_dict(payload, "payload")

    construction_class = data.get("construction_class", "medium")
    if (
        not isinstance(construction_class, str)
        or construction_class not in _ISO13790_CONSTRUCTION_CLASSES
    ):
        valid = ", ".join(_ISO13790_CONSTRUCTION_CLASSES)
        raise ValueError(
            f"'construction_class' must be one of ({valid}), got {construction_class!r}."
        )
    c_m_spec, a_m_ratio = _ISO13790_CONSTRUCTION_CLASSES[construction_class]

    floor_area_m2: float | None = None
    if data.get("floor_area_m2") is not None:
        floor_area_m2 = _require_finite_float(
            data["floor_area_m2"], "floor_area_m2", strictly_positive=True
        )

    if data.get("c_m_j_per_k") is not None:
        c_m = _require_finite_float(
            data["c_m_j_per_k"], "c_m_j_per_k", strictly_positive=True
        )
    else:
        if floor_area_m2 is None:
            raise ValueError(
                "'floor_area_m2' is required when 'c_m_j_per_k' is not provided."
            )
        c_m = c_m_spec * floor_area_m2

    if data.get("a_m_m2") is not None:
        a_m = _require_finite_float(data["a_m_m2"], "a_m_m2", strictly_positive=True)
    else:
        if floor_area_m2 is None:
            raise ValueError(
                "'floor_area_m2' is required when 'a_m_m2' is not provided."
            )
        a_m = a_m_ratio * floor_area_m2

    if data.get("a_tot_m2") is not None:
        a_tot = _require_finite_float(
            data["a_tot_m2"], "a_tot_m2", strictly_positive=True
        )
    else:
        if floor_area_m2 is None:
            raise ValueError(
                "'floor_area_m2' is required when 'a_tot_m2' is not provided."
            )
        a_tot = _DEFAULT_A_TOT_FACTOR * floor_area_m2

    if a_m > a_tot:
        raise ValueError(f"'a_m_m2' ({a_m}) must not exceed 'a_tot_m2' ({a_tot}).")

    h_is = (
        _require_finite_float(
            data["h_is_w_per_m2k"], "h_is_w_per_m2k", strictly_positive=True
        )
        if data.get("h_is_w_per_m2k") is not None
        else _DEFAULT_H_IS_W_PER_M2K
    )
    h_ms = (
        _require_finite_float(
            data["h_ms_w_per_m2k"], "h_ms_w_per_m2k", strictly_positive=True
        )
        if data.get("h_ms_w_per_m2k") is not None
        else _DEFAULT_H_MS_W_PER_M2K
    )

    h_tr_is = h_is * a_tot
    h_tr_ms = h_ms * a_m

    # Opaque envelope conductance H_tr_op [W/K]
    if data.get("h_tr_op_w_per_k") is not None:
        h_tr_op = _require_finite_float(
            data["h_tr_op_w_per_k"], "h_tr_op_w_per_k", strictly_positive=True
        )
    elif (
        data.get("u_opaque_w_per_m2k") is not None
        and data.get("a_opaque_m2") is not None
    ):
        u_op = _require_finite_float(
            data["u_opaque_w_per_m2k"], "u_opaque_w_per_m2k", strictly_positive=True
        )
        a_op = _require_finite_float(
            data["a_opaque_m2"], "a_opaque_m2", strictly_positive=True
        )
        h_tr_op = u_op * a_op
    else:
        raise ValueError(
            "'h_tr_op_w_per_k' (or both 'u_opaque_w_per_m2k' and 'a_opaque_m2') is required."
        )

    if h_tr_op >= h_tr_ms:
        raise ValueError(
            f"'h_tr_op_w_per_k' ({h_tr_op}) must be strictly less than "
            f"'h_tr_ms_w_per_k' ({h_tr_ms}) so H_tr_em > 0."
        )
    h_tr_em = 1.0 / ((1.0 / h_tr_op) - (1.0 / h_tr_ms))

    # Window conductance H_tr_w [W/K]
    if data.get("h_tr_w_w_per_k") is not None:
        h_tr_w = _require_finite_float(
            data["h_tr_w_w_per_k"], "h_tr_w_w_per_k", min_value=0.0
        )
    elif (
        data.get("u_window_w_per_m2k") is not None
        and data.get("a_window_m2") is not None
    ):
        u_w = _require_finite_float(
            data["u_window_w_per_m2k"], "u_window_w_per_m2k", min_value=0.0
        )
        a_w = _require_finite_float(data["a_window_m2"], "a_window_m2", min_value=0.0)
        h_tr_w = u_w * a_w
    else:
        h_tr_w = 0.0

    # Ventilation conductance H_ve [W/K]
    if data.get("h_ve_w_per_k") is not None:
        h_ve = _require_finite_float(
            data["h_ve_w_per_k"], "h_ve_w_per_k", min_value=0.0
        )
    elif data.get("ach") is not None and data.get("volume_m3") is not None:
        ach = _require_finite_float(data["ach"], "ach", min_value=0.0)
        vol = _require_finite_float(
            data["volume_m3"], "volume_m3", strictly_positive=True
        )
        h_ve = ach * vol * _AIR_VOLUMETRIC_HEAT_CAP_J_PER_M3K / _SECONDS_PER_HOUR
    else:
        h_ve = 0.0

    # ISO 13790 §C.2 aggregate conductances (exact, singularity-free at H_ve=0 / H_tr_2=0)
    h_tr_1 = 0.0 if h_ve == 0.0 else (h_ve * h_tr_is) / (h_ve + h_tr_is)
    h_tr_2 = h_tr_1 + h_tr_w
    h_tr_3 = 0.0 if h_tr_2 == 0.0 else (h_tr_2 * h_tr_ms) / (h_tr_2 + h_tr_ms)

    h_tot = math.fsum([h_tr_op, h_tr_w, h_ve])
    time_constant_hours = c_m / (_SECONDS_PER_HOUR * (h_tr_3 + h_tr_em))

    # ISO 13790 §C.2 radiant heat-gain split fractions
    f_mass = a_m / a_tot
    raw_window_loss_frac = h_tr_w / (h_ms * a_tot)
    f_surface = max(0.0, 1.0 - f_mass - raw_window_loss_frac)
    f_window_loss = max(0.0, 1.0 - f_mass - f_surface)

    return {
        "construction_class": construction_class,
        "floor_area_m2": floor_area_m2,
        "c_m_j_per_k": c_m,
        "c_m_kwh_per_k": c_m / _JOULES_PER_KWH,
        "a_m_m2": a_m,
        "a_tot_m2": a_tot,
        "h_is_w_per_m2k": h_is,
        "h_ms_w_per_m2k": h_ms,
        "h_tr_is_w_per_k": h_tr_is,
        "h_tr_ms_w_per_k": h_tr_ms,
        "h_tr_op_w_per_k": h_tr_op,
        "h_tr_em_w_per_k": h_tr_em,
        "h_tr_w_w_per_k": h_tr_w,
        "h_ve_w_per_k": h_ve,
        "h_tr_1_w_per_k": h_tr_1,
        "h_tr_2_w_per_k": h_tr_2,
        "h_tr_3_w_per_k": h_tr_3,
        "h_tot_w_per_k": h_tot,
        "time_constant_hours": time_constant_hours,
        "gain_split_mass_fraction": f_mass,
        "gain_split_surface_fraction": f_surface,
        "gain_split_window_loss_fraction": f_window_loss,
    }


def step_5r1c_network(payload: dict[str, Any]) -> dict[str, Any]:
    """Advance the ISO 13790 §C.3 Crank-Nicolson 5R1C network by a single step.

    Args:
        payload: Step input dict with:
            - ``params`` (dict): output of ``build_5r1c_parameters`` or raw building dict.
            - ``t_m_prev_c`` (float): thermal mass temperature at start of step [°C].
            - ``t_out_c`` (float): outdoor air temperature [°C].
            - ``t_sup_c`` (float, optional): ventilation supply air temperature [°C];
              defaults to ``t_out_c``.
            - ``phi_int_w`` (float, optional, default 0.0): internal heat gains [W].
            - ``phi_sol_w`` (float, optional, default 0.0): solar heat gains [W].
            - ``phi_hc_w`` (float, optional, default 0.0): HVAC heating (>0) /
              cooling (<0) power injected at the air node [W].
            - ``dt_seconds`` (float > 0, optional, default 3600.0): timestep [s].

    Returns:
        Dictionary of updated node temperatures (``t_m_next_c``, ``t_m_avg_c``,
        ``t_s_c``, ``t_air_c``, ``t_op_c``), heat-gain components, envelope
        losses, and exact single-step energy conservation reconciliation.
    """
    data = _require_dict(payload, "payload")
    params = _extract_params(data.get("params"))

    t_m_prev_c = _require_finite_float(data.get("t_m_prev_c"), "t_m_prev_c")
    t_out_c = _require_finite_float(data.get("t_out_c"), "t_out_c")
    t_sup_c = (
        _require_finite_float(data["t_sup_c"], "t_sup_c")
        if data.get("t_sup_c") is not None
        else t_out_c
    )
    phi_int_w = (
        _require_finite_float(data["phi_int_w"], "phi_int_w")
        if data.get("phi_int_w") is not None
        else 0.0
    )
    phi_sol_w = (
        _require_finite_float(data["phi_sol_w"], "phi_sol_w")
        if data.get("phi_sol_w") is not None
        else 0.0
    )
    phi_hc_w = (
        _require_finite_float(data["phi_hc_w"], "phi_hc_w")
        if data.get("phi_hc_w") is not None
        else 0.0
    )
    dt_seconds = (
        _require_finite_float(data["dt_seconds"], "dt_seconds", strictly_positive=True)
        if data.get("dt_seconds") is not None
        else _DEFAULT_DT_SECONDS
    )

    c_m: float = params["c_m_j_per_k"]
    step = _step_core(
        t_m_prev_c=t_m_prev_c,
        t_out_c=t_out_c,
        t_sup_c=t_sup_c,
        phi_int_w=phi_int_w,
        phi_sol_w=phi_sol_w,
        phi_hc_w=phi_hc_w,
        dt_seconds=dt_seconds,
        c_m=c_m,
        h_tr_is=params["h_tr_is_w_per_k"],
        h_tr_ms=params["h_tr_ms_w_per_k"],
        h_tr_em=params["h_tr_em_w_per_k"],
        h_tr_w=params["h_tr_w_w_per_k"],
        h_ve=params["h_ve_w_per_k"],
        h_tr_1=params["h_tr_1_w_per_k"],
        h_tr_2=params["h_tr_2_w_per_k"],
        h_tr_3=params["h_tr_3_w_per_k"],
        f_mass=params["gain_split_mass_fraction"],
        f_surface=params["gain_split_surface_fraction"],
        f_window_loss=params["gain_split_window_loss_fraction"],
    )

    w_to_kwh = dt_seconds / _JOULES_PER_KWH
    delta_mass_kwh = c_m * (step["t_m_next_c"] - t_m_prev_c) / _JOULES_PER_KWH
    effective_gains_kwh = step["effective_gains_w"] * w_to_kwh
    window_gain_loss_kwh = step["window_gain_loss_w"] * w_to_kwh
    hvac_net_kwh = phi_hc_w * w_to_kwh
    envelope_loss_kwh = step["envelope_loss_w"] * w_to_kwh

    residual, reconciled = _is_energy_reconciled(
        delta_mass_kwh=delta_mass_kwh,
        effective_gains_kwh=effective_gains_kwh,
        hvac_net_kwh=hvac_net_kwh,
        envelope_loss_kwh=envelope_loss_kwh,
    )

    return {
        **step,
        "dt_seconds": dt_seconds,
        "delta_mass_energy_kwh_th": delta_mass_kwh,
        "effective_gains_kwh_th": effective_gains_kwh,
        "window_gain_loss_kwh_th": window_gain_loss_kwh,
        "hvac_net_kwh_th": hvac_net_kwh,
        "envelope_loss_kwh_th": envelope_loss_kwh,
        "energy_balance_residual_kwh_th": residual,
        "energy_balance_reconciled": reconciled,
    }


def simulate_thermal_envelope(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate a multi-step 5R1C thermal horizon with energy and comfort accounting.

    Supports three operating modes:
    - ``"free_float"``: zero HVAC power (``phi_hc_w = 0``).
    - ``"setpoint_control"``: ISO 13790 §C.4.2 exact linear interpolation to keep
      operative or air temperature within ``[t_heat_set_c, t_cool_set_c]``,
      subject to optional ``max_heat_w`` and ``max_cool_w`` capacity bounds.
    - ``"explicit_dispatch"``: applies user-supplied ``phi_hc_w`` profile [W].

    Args:
        payload: Simulation input dict containing ``params``, ``t_m_init_c``,
            ``t_out_c`` sequence, optional ``t_sup_c``, ``phi_int_w``,
            ``phi_sol_w``, ``dt_seconds``, ``mode``, control setpoints/limits,
            EN 16798-1 comfort bounds, and ``include_series`` flag.

    Returns:
        Dictionary of energy totals [kWh_th], peak HVAC power [W], EN 16798-1
        discomfort degree-hours [K·h], exact discrete energy balance
        reconciliation, temperature extrema, and optional per-step ``series``.
    """
    data = _require_dict(payload, "payload")
    params = _extract_params(data.get("params"))

    t_m_init_c = _require_finite_float(data.get("t_m_init_c"), "t_m_init_c")
    t_out_series = _require_float_sequence(data.get("t_out_c"), "t_out_c")
    n_steps = len(t_out_series)

    t_sup_series = (
        _resolve_series(data["t_sup_c"], "t_sup_c", n_steps)
        if data.get("t_sup_c") is not None
        else list(t_out_series)
    )
    phi_int_series = _resolve_series(
        data.get("phi_int_w"), "phi_int_w", n_steps, default=0.0
    )
    phi_sol_series = _resolve_series(
        data.get("phi_sol_w"), "phi_sol_w", n_steps, default=0.0
    )

    dt_seconds = (
        _require_finite_float(data["dt_seconds"], "dt_seconds", strictly_positive=True)
        if data.get("dt_seconds") is not None
        else _DEFAULT_DT_SECONDS
    )

    mode = data.get("mode", "setpoint_control")
    if not isinstance(mode, str) or mode not in _VALID_SIM_MODES:
        valid_modes = ", ".join(sorted(_VALID_SIM_MODES))
        raise ValueError(f"'mode' must be one of ({valid_modes}), got {mode!r}.")

    control_node = data.get("control_node", "operative")
    if not isinstance(control_node, str) or control_node not in _VALID_CONTROL_NODES:
        valid_nodes = ", ".join(sorted(_VALID_CONTROL_NODES))
        raise ValueError(
            f"'control_node' must be one of ({valid_nodes}), got {control_node!r}."
        )

    include_series = (
        _require_bool(data["include_series"], "include_series")
        if data.get("include_series") is not None
        else True
    )

    t_heat_series: list[float] = []
    t_cool_series: list[float] = []
    phi_hc_dispatch: list[float] = []
    max_heat_w: float | None = None
    max_cool_w: float | None = None

    if mode == "explicit_dispatch":
        phi_hc_dispatch = _resolve_series(data.get("phi_hc_w"), "phi_hc_w", n_steps)
    elif mode == "setpoint_control":
        t_heat_series = _resolve_series(
            data.get("t_heat_set_c"), "t_heat_set_c", n_steps, default=20.0
        )
        t_cool_series = _resolve_series(
            data.get("t_cool_set_c"), "t_cool_set_c", n_steps, default=26.0
        )
        for idx in range(n_steps):
            if t_heat_series[idx] > t_cool_series[idx]:
                raise ValueError(
                    f"Inverted setpoint bounds at step {idx}: "
                    f"t_heat_set_c ({t_heat_series[idx]}) > "
                    f"t_cool_set_c ({t_cool_series[idx]})."
                )
        if data.get("max_heat_w") is not None:
            max_heat_w = _require_finite_float(
                data["max_heat_w"], "max_heat_w", min_value=0.0
            )
        if data.get("max_cool_w") is not None:
            max_cool_w = _require_finite_float(
                data["max_cool_w"], "max_cool_w", min_value=0.0
            )

    fallback_min = 20.0
    fallback_max = 26.0
    if (
        mode == "setpoint_control"
        and data.get("t_heat_set_c") is not None
        and not _is_sequence_not_str(data.get("t_heat_set_c"))
    ):
        fallback_min = t_heat_series[0]
    if (
        mode == "setpoint_control"
        and data.get("t_cool_set_c") is not None
        and not _is_sequence_not_str(data.get("t_cool_set_c"))
    ):
        fallback_max = t_cool_series[0]

    comfort_min_c, comfort_max_c = _resolve_comfort_bounds(
        data,
        min_key="comfort_min_c",
        max_key="comfort_max_c",
        fallback_min=fallback_min,
        fallback_max=fallback_max,
    )

    c_m: float = params["c_m_j_per_k"]
    h_tr_is: float = params["h_tr_is_w_per_k"]
    h_tr_ms: float = params["h_tr_ms_w_per_k"]
    h_tr_em: float = params["h_tr_em_w_per_k"]
    h_tr_w: float = params["h_tr_w_w_per_k"]
    h_ve: float = params["h_ve_w_per_k"]
    h_tr_1: float = params["h_tr_1_w_per_k"]
    h_tr_2: float = params["h_tr_2_w_per_k"]
    h_tr_3: float = params["h_tr_3_w_per_k"]
    f_mass: float = params["gain_split_mass_fraction"]
    f_surface: float = params["gain_split_surface_fraction"]
    f_window_loss: float = params["gain_split_window_loss_fraction"]

    d_top_d_phi, d_tair_d_phi = _compute_hvac_sensitivities(
        c_m=c_m,
        h_tr_is=h_tr_is,
        h_tr_ms=h_tr_ms,
        h_tr_em=h_tr_em,
        h_ve=h_ve,
        h_tr_2=h_tr_2,
        h_tr_3=h_tr_3,
        dt_seconds=dt_seconds,
    )
    ctrl_key = "t_op_c" if control_node == "operative" else "t_air_c"
    ctrl_sensitivity = d_top_d_phi if control_node == "operative" else d_tair_d_phi

    w_to_kwh = dt_seconds / _JOULES_PER_KWH
    dt_hours = dt_seconds / _SECONDS_PER_HOUR

    heating_terms: list[float] = []
    cooling_terms: list[float] = []
    raw_gains_terms: list[float] = []
    window_loss_terms: list[float] = []
    effective_gains_terms: list[float] = []
    envelope_loss_terms: list[float] = []
    underheat_terms: list[float] = []
    overheat_terms: list[float] = []
    violation_hour_terms: list[float] = []
    t_op_all: list[float] = []

    series_t_m: list[float] = []
    series_t_m_avg: list[float] = []
    series_t_s: list[float] = []
    series_t_air: list[float] = []
    series_t_op: list[float] = []
    series_phi_hc: list[float] = []
    series_env_loss: list[float] = []
    series_eff_gains: list[float] = []
    series_win_gain_loss: list[float] = []

    peak_heating_w = 0.0
    peak_cooling_w = 0.0
    t_op_min = math.inf
    t_op_max = -math.inf
    t_air_min = math.inf
    t_air_max = -math.inf

    t_m_curr = t_m_init_c
    for idx in range(n_steps):
        t_out = t_out_series[idx]
        t_sup = t_sup_series[idx]
        phi_int = phi_int_series[idx]
        phi_sol = phi_sol_series[idx]

        if mode == "free_float":
            step = _step_core(
                t_m_prev_c=t_m_curr,
                t_out_c=t_out,
                t_sup_c=t_sup,
                phi_int_w=phi_int,
                phi_sol_w=phi_sol,
                phi_hc_w=0.0,
                dt_seconds=dt_seconds,
                c_m=c_m,
                h_tr_is=h_tr_is,
                h_tr_ms=h_tr_ms,
                h_tr_em=h_tr_em,
                h_tr_w=h_tr_w,
                h_ve=h_ve,
                h_tr_1=h_tr_1,
                h_tr_2=h_tr_2,
                h_tr_3=h_tr_3,
                f_mass=f_mass,
                f_surface=f_surface,
                f_window_loss=f_window_loss,
            )
        elif mode == "explicit_dispatch":
            step = _step_core(
                t_m_prev_c=t_m_curr,
                t_out_c=t_out,
                t_sup_c=t_sup,
                phi_int_w=phi_int,
                phi_sol_w=phi_sol,
                phi_hc_w=phi_hc_dispatch[idx],
                dt_seconds=dt_seconds,
                c_m=c_m,
                h_tr_is=h_tr_is,
                h_tr_ms=h_tr_ms,
                h_tr_em=h_tr_em,
                h_tr_w=h_tr_w,
                h_ve=h_ve,
                h_tr_1=h_tr_1,
                h_tr_2=h_tr_2,
                h_tr_3=h_tr_3,
                f_mass=f_mass,
                f_surface=f_surface,
                f_window_loss=f_window_loss,
            )
        else:
            # ISO 13790 §C.4.2 exact linear setpoint tracking
            step = _step_core(
                t_m_prev_c=t_m_curr,
                t_out_c=t_out,
                t_sup_c=t_sup,
                phi_int_w=phi_int,
                phi_sol_w=phi_sol,
                phi_hc_w=0.0,
                dt_seconds=dt_seconds,
                c_m=c_m,
                h_tr_is=h_tr_is,
                h_tr_ms=h_tr_ms,
                h_tr_em=h_tr_em,
                h_tr_w=h_tr_w,
                h_ve=h_ve,
                h_tr_1=h_tr_1,
                h_tr_2=h_tr_2,
                h_tr_3=h_tr_3,
                f_mass=f_mass,
                f_surface=f_surface,
                f_window_loss=f_window_loss,
            )
            t_ctrl_free = step[ctrl_key]
            t_heat_set = t_heat_series[idx]
            t_cool_set = t_cool_series[idx]
            phi_req = 0.0
            if t_ctrl_free < t_heat_set:
                phi_req = (t_heat_set - t_ctrl_free) / ctrl_sensitivity
                if max_heat_w is not None:
                    phi_req = min(phi_req, max_heat_w)
            elif t_ctrl_free > t_cool_set:
                phi_req = (t_cool_set - t_ctrl_free) / ctrl_sensitivity
                if max_cool_w is not None:
                    phi_req = max(phi_req, -max_cool_w)

            if phi_req != 0.0:
                step = _step_core(
                    t_m_prev_c=t_m_curr,
                    t_out_c=t_out,
                    t_sup_c=t_sup,
                    phi_int_w=phi_int,
                    phi_sol_w=phi_sol,
                    phi_hc_w=phi_req,
                    dt_seconds=dt_seconds,
                    c_m=c_m,
                    h_tr_is=h_tr_is,
                    h_tr_ms=h_tr_ms,
                    h_tr_em=h_tr_em,
                    h_tr_w=h_tr_w,
                    h_ve=h_ve,
                    h_tr_1=h_tr_1,
                    h_tr_2=h_tr_2,
                    h_tr_3=h_tr_3,
                    f_mass=f_mass,
                    f_surface=f_surface,
                    f_window_loss=f_window_loss,
                )

        t_m_curr = step["t_m_next_c"]
        phi_hc = step["phi_hc_w"]
        t_op = step["t_op_c"]
        t_air = step["t_air_c"]

        if phi_hc > 0.0:
            heating_terms.append(phi_hc * w_to_kwh)
            if phi_hc > peak_heating_w:
                peak_heating_w = phi_hc
        elif phi_hc < 0.0:
            cool_w = -phi_hc
            cooling_terms.append(cool_w * w_to_kwh)
            if cool_w > peak_cooling_w:
                peak_cooling_w = cool_w

        raw_gains_terms.append((phi_int + phi_sol) * w_to_kwh)
        window_loss_terms.append(step["window_gain_loss_w"] * w_to_kwh)
        effective_gains_terms.append(step["effective_gains_w"] * w_to_kwh)
        envelope_loss_terms.append(step["envelope_loss_w"] * w_to_kwh)

        under_diff = comfort_min_c - t_op
        if under_diff > _COMFORT_EPS_C:
            underheat_terms.append(under_diff * dt_hours)
        over_diff = t_op - comfort_max_c
        if over_diff > _COMFORT_EPS_C:
            overheat_terms.append(over_diff * dt_hours)
        if (
            under_diff > _COMFORT_VIOLATION_EPS_C
            or over_diff > _COMFORT_VIOLATION_EPS_C
        ):
            violation_hour_terms.append(dt_hours)

        t_op_all.append(t_op)
        if t_op < t_op_min:
            t_op_min = t_op
        if t_op > t_op_max:
            t_op_max = t_op
        if t_air < t_air_min:
            t_air_min = t_air
        if t_air > t_air_max:
            t_air_max = t_air

        if include_series:
            series_t_m.append(t_m_curr)
            series_t_m_avg.append(step["t_m_avg_c"])
            series_t_s.append(step["t_s_c"])
            series_t_air.append(t_air)
            series_t_op.append(t_op)
            series_phi_hc.append(phi_hc)
            series_env_loss.append(step["envelope_loss_w"])
            series_eff_gains.append(step["effective_gains_w"])
            series_win_gain_loss.append(step["window_gain_loss_w"])

    heating_kwh = math.fsum(heating_terms)
    cooling_kwh = math.fsum(cooling_terms)
    net_hvac_kwh = math.fsum([heating_kwh, -cooling_kwh])
    raw_gains_kwh = math.fsum(raw_gains_terms)
    window_gain_loss_kwh = math.fsum(window_loss_terms)
    effective_gains_kwh = math.fsum(effective_gains_terms)
    envelope_loss_kwh = math.fsum(envelope_loss_terms)
    delta_mass_kwh = c_m * (t_m_curr - t_m_init_c) / _JOULES_PER_KWH

    residual, reconciled = _is_energy_reconciled(
        delta_mass_kwh=delta_mass_kwh,
        effective_gains_kwh=effective_gains_kwh,
        hvac_net_kwh=net_hvac_kwh,
        envelope_loss_kwh=envelope_loss_kwh,
    )

    underheat_kh = math.fsum(underheat_terms)
    overheat_kh = math.fsum(overheat_terms)
    total_discomfort_kh = math.fsum([underheat_kh, overheat_kh])
    total_hours = n_steps * dt_hours
    comfort_violation_hours = math.fsum(violation_hour_terms)
    comfort_compliance_pct = 100.0 * max(
        0.0, 1.0 - (comfort_violation_hours / total_hours)
    )

    result: dict[str, Any] = {
        "mode": mode,
        "steps": n_steps,
        "dt_seconds": dt_seconds,
        "total_hours": total_hours,
        "t_m_init_c": t_m_init_c,
        "t_m_final_c": t_m_curr,
        "heating_kwh_th": heating_kwh,
        "cooling_kwh_th": cooling_kwh,
        "net_hvac_kwh_th": net_hvac_kwh,
        "peak_heating_w": peak_heating_w,
        "peak_cooling_w": peak_cooling_w,
        "raw_gains_kwh_th": raw_gains_kwh,
        "window_gain_loss_kwh_th": window_gain_loss_kwh,
        "effective_gains_kwh_th": effective_gains_kwh,
        "envelope_loss_kwh_th": envelope_loss_kwh,
        "delta_mass_energy_kwh_th": delta_mass_kwh,
        "energy_balance_residual_kwh_th": residual,
        "energy_balance_reconciled": reconciled,
        "comfort_min_c": comfort_min_c,
        "comfort_max_c": comfort_max_c,
        "underheat_kh": underheat_kh,
        "overheat_kh": overheat_kh,
        "total_discomfort_kh": total_discomfort_kh,
        "comfort_violation_hours": comfort_violation_hours,
        "comfort_compliance_pct": comfort_compliance_pct,
        "t_op_min_c": t_op_min,
        "t_op_max_c": t_op_max,
        "t_op_mean_c": math.fsum(t_op_all) / n_steps,
        "t_air_min_c": t_air_min,
        "t_air_max_c": t_air_max,
    }
    if include_series:
        result["series"] = {
            "t_m_c": series_t_m,
            "t_m_avg_c": series_t_m_avg,
            "t_s_c": series_t_s,
            "t_air_c": series_t_air,
            "t_op_c": series_t_op,
            "phi_hc_w": series_phi_hc,
            "envelope_loss_w": series_env_loss,
            "effective_gains_w": series_eff_gains,
            "window_gain_loss_w": series_win_gain_loss,
        }
    return result


def quantify_thermal_flexibility(payload: dict[str, Any]) -> dict[str, Any]:
    """Quantify EN 16798-1 comfort-band pre-heating and coasting flexibility.

    Starting from ``t_m_init_c`` under given weather/gain conditions and comfort
    band ``[t_min_c, t_max_c]``:
    - **Upward pre-heating flexibility**: charges at ``max_heat_w`` until
      operative temperature reaches ``t_max_c`` (or horizon ends), quantifying
      extra thermal energy absorbed above baseline heating (``preheat_kwh_th``),
      stored mass energy (``preheat_stored_mass_kwh_th``), and charging duration
      (``preheat_hours``).
    - **Downward coasting / load-shedding flexibility**: turns HVAC off
      (``phi_hc_w = 0``) until operative temperature drifts below ``t_min_c``
      (or horizon ends), quantifying exact coasting duration
      (``coasting_hours``) and deferred baseline heating (``shed_kwh_th``).

    Args:
        payload: Flexibility assessment dict containing ``params``,
            ``t_m_init_c``, ``t_out_c`` (scalar or sequence), optional
            ``t_sup_c``, ``phi_int_w``, ``phi_sol_w``, ``horizon_steps``,
            ``dt_seconds``, ``max_heat_w`` (> 0), optional ``max_cool_w``,
            and comfort bounds (``t_min_c``/``t_max_c`` or ``comfort_category``).

    Returns:
        Dictionary of upward pre-heating and downward coasting flexibility
        metrics, baseline reference energy, and thermal mass capacity figures.
    """
    data = _require_dict(payload, "payload")
    params = _extract_params(data.get("params"))

    t_m_init_c = _require_finite_float(data.get("t_m_init_c"), "t_m_init_c")
    max_heat_w = _require_finite_float(
        data.get("max_heat_w"), "max_heat_w", strictly_positive=True
    )
    max_cool_w: float | None = (
        _require_finite_float(data["max_cool_w"], "max_cool_w", min_value=0.0)
        if data.get("max_cool_w") is not None
        else None
    )
    dt_seconds = (
        _require_finite_float(data["dt_seconds"], "dt_seconds", strictly_positive=True)
        if data.get("dt_seconds") is not None
        else _DEFAULT_DT_SECONDS
    )

    raw_t_out = data.get("t_out_c")
    if raw_t_out is None:
        raise ValueError("'t_out_c' is required.")

    if _is_sequence_not_str(raw_t_out):
        t_out_series = _require_float_sequence(raw_t_out, "t_out_c")
        horizon_steps = len(t_out_series)
        if data.get("horizon_steps") is not None:
            requested_steps = _require_positive_int(
                data["horizon_steps"], "horizon_steps"
            )
            if requested_steps != horizon_steps:
                raise ValueError(
                    f"'horizon_steps' ({requested_steps}) must match "
                    f"len(t_out_c) ({horizon_steps})."
                )
    else:
        horizon_steps = (
            _require_positive_int(data["horizon_steps"], "horizon_steps")
            if data.get("horizon_steps") is not None
            else _DEFAULT_HORIZON_STEPS
        )
        t_out_scalar = _require_finite_float(raw_t_out, "t_out_c")
        t_out_series = [t_out_scalar] * horizon_steps

    t_sup_series = (
        _resolve_series(data["t_sup_c"], "t_sup_c", horizon_steps)
        if data.get("t_sup_c") is not None
        else list(t_out_series)
    )
    phi_int_series = _resolve_series(
        data.get("phi_int_w"), "phi_int_w", horizon_steps, default=0.0
    )
    phi_sol_series = _resolve_series(
        data.get("phi_sol_w"), "phi_sol_w", horizon_steps, default=0.0
    )

    t_min_c, t_max_c = _resolve_comfort_bounds(
        data,
        min_key="t_min_c",
        max_key="t_max_c",
        fallback_min=20.0,
        fallback_max=26.0,
    )

    default_heat_set = min(t_max_c, max(t_min_c, t_m_init_c))
    t_heat_set_c = (
        _require_finite_float(data["t_heat_set_c"], "t_heat_set_c")
        if data.get("t_heat_set_c") is not None
        else default_heat_set
    )
    t_cool_set_c = (
        _require_finite_float(data["t_cool_set_c"], "t_cool_set_c")
        if data.get("t_cool_set_c") is not None
        else t_max_c
    )
    if t_heat_set_c > t_cool_set_c:
        raise ValueError(
            f"Inverted baseline setpoints: 't_heat_set_c' ({t_heat_set_c}) "
            f"> 't_cool_set_c' ({t_cool_set_c})."
        )

    # 1. Baseline setpoint-tracking trajectory over the horizon
    baseline = simulate_thermal_envelope(
        {
            "params": params,
            "t_m_init_c": t_m_init_c,
            "t_out_c": t_out_series,
            "t_sup_c": t_sup_series,
            "phi_int_w": phi_int_series,
            "phi_sol_w": phi_sol_series,
            "dt_seconds": dt_seconds,
            "mode": "setpoint_control",
            "t_heat_set_c": t_heat_set_c,
            "t_cool_set_c": t_cool_set_c,
            "max_heat_w": max_heat_w,
            "max_cool_w": max_cool_w,
            "comfort_min_c": t_min_c,
            "comfort_max_c": t_max_c,
            "include_series": True,
        }
    )
    base_series: dict[str, list[float]] = baseline["series"]
    base_phi_hc: list[float] = base_series["phi_hc_w"]
    base_t_m_series: list[float] = base_series["t_m_c"]

    c_m: float = params["c_m_j_per_k"]
    h_tr_is: float = params["h_tr_is_w_per_k"]
    h_tr_ms: float = params["h_tr_ms_w_per_k"]
    h_tr_em: float = params["h_tr_em_w_per_k"]
    h_tr_w: float = params["h_tr_w_w_per_k"]
    h_ve: float = params["h_ve_w_per_k"]
    h_tr_1: float = params["h_tr_1_w_per_k"]
    h_tr_2: float = params["h_tr_2_w_per_k"]
    h_tr_3: float = params["h_tr_3_w_per_k"]
    f_mass: float = params["gain_split_mass_fraction"]
    f_surface: float = params["gain_split_surface_fraction"]
    f_window_loss: float = params["gain_split_window_loss_fraction"]

    d_top_d_phi, _ = _compute_hvac_sensitivities(
        c_m=c_m,
        h_tr_is=h_tr_is,
        h_tr_ms=h_tr_ms,
        h_tr_em=h_tr_em,
        h_ve=h_ve,
        h_tr_2=h_tr_2,
        h_tr_3=h_tr_3,
        dt_seconds=dt_seconds,
    )

    dt_hours = dt_seconds / _SECONDS_PER_HOUR
    w_to_kwh = dt_seconds / _JOULES_PER_KWH

    # 2. Upward pre-heating charging simulation
    preheat_kwh_terms: list[float] = []
    preheat_hour_terms: list[float] = []
    t_m_pre = t_m_init_c
    preheat_horizon_capped = True
    preheat_peak_t_op = -math.inf
    last_preheat_idx = -1

    for idx in range(horizon_steps):
        t_out = t_out_series[idx]
        t_sup = t_sup_series[idx]
        phi_int = phi_int_series[idx]
        phi_sol = phi_sol_series[idx]
        phi_base_heat = max(0.0, base_phi_hc[idx])

        step_full = _step_core(
            t_m_prev_c=t_m_pre,
            t_out_c=t_out,
            t_sup_c=t_sup,
            phi_int_w=phi_int,
            phi_sol_w=phi_sol,
            phi_hc_w=max_heat_w,
            dt_seconds=dt_seconds,
            c_m=c_m,
            h_tr_is=h_tr_is,
            h_tr_ms=h_tr_ms,
            h_tr_em=h_tr_em,
            h_tr_w=h_tr_w,
            h_ve=h_ve,
            h_tr_1=h_tr_1,
            h_tr_2=h_tr_2,
            h_tr_3=h_tr_3,
            f_mass=f_mass,
            f_surface=f_surface,
            f_window_loss=f_window_loss,
        )
        t_op_full = step_full["t_op_c"]

        if t_op_full <= t_max_c + _COMFORT_EPS_C:
            t_m_pre = step_full["t_m_next_c"]
            last_preheat_idx = idx
            if t_op_full > preheat_peak_t_op:
                preheat_peak_t_op = t_op_full
            extra_w = max(0.0, max_heat_w - phi_base_heat)
            if extra_w > 0.0:
                preheat_kwh_terms.append(extra_w * w_to_kwh)
                preheat_hour_terms.append(dt_hours)
        else:
            # Solve exact power phi_cap in [0, max_heat_w] that lands at t_op == t_max_c
            step_zero = _step_core(
                t_m_prev_c=t_m_pre,
                t_out_c=t_out,
                t_sup_c=t_sup,
                phi_int_w=phi_int,
                phi_sol_w=phi_sol,
                phi_hc_w=0.0,
                dt_seconds=dt_seconds,
                c_m=c_m,
                h_tr_is=h_tr_is,
                h_tr_ms=h_tr_ms,
                h_tr_em=h_tr_em,
                h_tr_w=h_tr_w,
                h_ve=h_ve,
                h_tr_1=h_tr_1,
                h_tr_2=h_tr_2,
                h_tr_3=h_tr_3,
                f_mass=f_mass,
                f_surface=f_surface,
                f_window_loss=f_window_loss,
            )
            t_op_zero = step_zero["t_op_c"]
            if t_op_zero < t_max_c:
                phi_cap = min(max_heat_w, max(0.0, (t_max_c - t_op_zero) / d_top_d_phi))
                step_cap = _step_core(
                    t_m_prev_c=t_m_pre,
                    t_out_c=t_out,
                    t_sup_c=t_sup,
                    phi_int_w=phi_int,
                    phi_sol_w=phi_sol,
                    phi_hc_w=phi_cap,
                    dt_seconds=dt_seconds,
                    c_m=c_m,
                    h_tr_is=h_tr_is,
                    h_tr_ms=h_tr_ms,
                    h_tr_em=h_tr_em,
                    h_tr_w=h_tr_w,
                    h_ve=h_ve,
                    h_tr_1=h_tr_1,
                    h_tr_2=h_tr_2,
                    h_tr_3=h_tr_3,
                    f_mass=f_mass,
                    f_surface=f_surface,
                    f_window_loss=f_window_loss,
                )
                t_m_pre = step_cap["t_m_next_c"]
                last_preheat_idx = idx
                if step_cap["t_op_c"] > preheat_peak_t_op:
                    preheat_peak_t_op = step_cap["t_op_c"]
                extra_w = max(0.0, phi_cap - phi_base_heat)
                if extra_w > 0.0:
                    preheat_kwh_terms.append(extra_w * w_to_kwh)
                    headroom_w = max_heat_w - phi_base_heat
                    if headroom_w > 0.0:
                        frac = min(1.0, extra_w / headroom_w)
                        preheat_hour_terms.append(frac * dt_hours)
            else:
                if preheat_peak_t_op == -math.inf:
                    preheat_peak_t_op = t_op_zero
            preheat_horizon_capped = False
            break

    preheat_kwh = math.fsum(preheat_kwh_terms)
    preheat_hours = math.fsum(preheat_hour_terms)
    base_ref_t_m = (
        base_t_m_series[last_preheat_idx] if last_preheat_idx >= 0 else t_m_init_c
    )
    preheat_stored_mass_kwh = max(0.0, c_m * (t_m_pre - base_ref_t_m) / _JOULES_PER_KWH)

    # 3. Downward coasting / load-shedding simulation (HVAC OFF)
    coasting_hour_terms: list[float] = []
    shed_kwh_terms: list[float] = []
    t_m_coast = t_m_init_c
    coasting_horizon_capped = True
    coasting_min_t_op = math.inf

    # Instantaneous start operative temperature at t_m_init_c with HVAC off
    phi_ia_0, phi_st_0, _, _ = _split_heat_gains(
        phi_int_series[0], phi_sol_series[0], f_mass, f_surface, f_window_loss
    )
    _, _, prev_t_op = _solve_surface_and_air(
        t_m_ref_c=t_m_init_c,
        t_out_c=t_out_series[0],
        t_sup_c=t_sup_series[0],
        phi_ia_w=phi_ia_0,
        phi_st_w=phi_st_0,
        phi_hc_w=0.0,
        h_tr_is=h_tr_is,
        h_tr_ms=h_tr_ms,
        h_tr_w=h_tr_w,
        h_ve=h_ve,
        h_tr_1=h_tr_1,
        h_tr_2=h_tr_2,
    )

    for idx in range(horizon_steps):
        step_off = _step_core(
            t_m_prev_c=t_m_coast,
            t_out_c=t_out_series[idx],
            t_sup_c=t_sup_series[idx],
            phi_int_w=phi_int_series[idx],
            phi_sol_w=phi_sol_series[idx],
            phi_hc_w=0.0,
            dt_seconds=dt_seconds,
            c_m=c_m,
            h_tr_is=h_tr_is,
            h_tr_ms=h_tr_ms,
            h_tr_em=h_tr_em,
            h_tr_w=h_tr_w,
            h_ve=h_ve,
            h_tr_1=h_tr_1,
            h_tr_2=h_tr_2,
            h_tr_3=h_tr_3,
            f_mass=f_mass,
            f_surface=f_surface,
            f_window_loss=f_window_loss,
        )
        t_op_off = step_off["t_op_c"]
        phi_base_heat = max(0.0, base_phi_hc[idx])

        if t_op_off >= t_min_c - _COMFORT_EPS_C:
            t_m_coast = step_off["t_m_next_c"]
            coasting_hour_terms.append(dt_hours)
            if phi_base_heat > 0.0:
                shed_kwh_terms.append(phi_base_heat * w_to_kwh)
            if t_op_off < coasting_min_t_op:
                coasting_min_t_op = t_op_off
            prev_t_op = t_op_off
        else:
            if prev_t_op > t_min_c and prev_t_op > t_op_off:
                frac = (prev_t_op - t_min_c) / (prev_t_op - t_op_off)
                frac = max(0.0, min(1.0, frac))
                coasting_hour_terms.append(frac * dt_hours)
                if phi_base_heat > 0.0:
                    shed_kwh_terms.append(frac * phi_base_heat * w_to_kwh)
                t_m_coast = t_m_coast + frac * (step_off["t_m_next_c"] - t_m_coast)
            if t_op_off < coasting_min_t_op:
                coasting_min_t_op = t_op_off
            coasting_horizon_capped = False
            break

    coasting_hours = math.fsum(coasting_hour_terms)
    shed_kwh = math.fsum(shed_kwh_terms)
    c_m_kwh_per_k = c_m / _JOULES_PER_KWH

    return {
        "horizon_steps": horizon_steps,
        "horizon_hours": horizon_steps * dt_hours,
        "dt_seconds": dt_seconds,
        "t_m_init_c": t_m_init_c,
        "t_min_c": t_min_c,
        "t_max_c": t_max_c,
        "max_heat_w": max_heat_w,
        "baseline_heating_kwh_th": baseline["heating_kwh_th"],
        "baseline_cooling_kwh_th": baseline["cooling_kwh_th"],
        "preheat_kwh_th": preheat_kwh,
        "max_preheat_kwh_th": preheat_kwh,
        "preheat_stored_mass_kwh_th": preheat_stored_mass_kwh,
        "preheat_hours": preheat_hours,
        "preheat_horizon_capped": preheat_horizon_capped,
        "preheat_peak_t_op_c": preheat_peak_t_op,
        "preheat_final_t_m_c": t_m_pre,
        "coasting_hours": coasting_hours,
        "coasting_horizon_capped": coasting_horizon_capped,
        "shed_kwh_th": shed_kwh,
        "coasting_min_t_op_c": coasting_min_t_op,
        "coasting_final_t_m_c": t_m_coast,
        "thermal_mass_capacity_kwh_per_k": c_m_kwh_per_k,
        "theoretical_band_storage_kwh_th": c_m_kwh_per_k * (t_max_c - t_min_c),
    }


def evaluate_building_thermal_flex(payload: dict[str, Any]) -> dict[str, Any]:
    """Orchestrate 5R1C parameterization, baseline simulation, and flexibility analysis.

    Args:
        payload: Unified request dict containing:
            - ``building`` (dict): inputs for ``build_5r1c_parameters``.
            - ``simulation`` (dict): inputs for ``simulate_thermal_envelope``
              (``params`` is populated automatically from ``building``).
            - ``flexibility`` (dict, optional): inputs for
              ``quantify_thermal_flexibility``. Missing fields (``t_m_init_c``,
              ``t_out_c``, ``dt_seconds``, ``max_heat_w``, comfort bounds) are
              inherited cleanly from ``simulation`` and its final state.

    Returns:
        Full evaluation receipt with ``parameters``, ``baseline_simulation``,
        ``thermal_flexibility``, and a compact ``summary`` dict.
    """
    data = _require_dict(payload, "payload")
    building_payload = _require_dict(data.get("building"), "building")
    sim_input = _require_dict(data.get("simulation"), "simulation")

    params = build_5r1c_parameters(building_payload)

    sim_payload: dict[str, Any] = {**sim_input, "params": params}
    baseline_sim = simulate_thermal_envelope(sim_payload)

    flex_raw = data.get("flexibility")
    flex_input: dict[str, Any] = (
        _require_dict(flex_raw, "flexibility") if flex_raw is not None else {}
    )

    flex_payload: dict[str, Any] = {
        "params": params,
        "t_m_init_c": flex_input.get("t_m_init_c", baseline_sim["t_m_final_c"]),
        "t_out_c": flex_input.get("t_out_c", sim_input.get("t_out_c")),
        "dt_seconds": flex_input.get("dt_seconds", baseline_sim["dt_seconds"]),
    }
    if flex_input.get("comfort_category") is None:
        flex_payload["t_min_c"] = baseline_sim["comfort_min_c"]
        flex_payload["t_max_c"] = baseline_sim["comfort_max_c"]

    for optional_key in (
        "t_sup_c",
        "phi_int_w",
        "phi_sol_w",
        "horizon_steps",
        "comfort_category",
        "t_min_c",
        "t_max_c",
        "t_heat_set_c",
        "t_cool_set_c",
        "max_heat_w",
        "max_cool_w",
    ):
        if optional_key in flex_input:
            flex_payload[optional_key] = flex_input[optional_key]
        elif optional_key in (
            "max_heat_w",
            "max_cool_w",
            "t_sup_c",
            "phi_int_w",
            "phi_sol_w",
        ):
            if optional_key in sim_input and flex_input.get("t_out_c") is None:
                flex_payload[optional_key] = sim_input[optional_key]
            elif (
                optional_key in ("max_heat_w", "max_cool_w")
                and optional_key in sim_input
            ):
                flex_payload[optional_key] = sim_input[optional_key]

    thermal_flex = quantify_thermal_flexibility(flex_payload)

    return {
        "parameters": params,
        "baseline_simulation": baseline_sim,
        "thermal_flexibility": thermal_flex,
        "summary": {
            "construction_class": params["construction_class"],
            "time_constant_hours": params["time_constant_hours"],
            "baseline_heating_kwh_th": baseline_sim["heating_kwh_th"],
            "baseline_cooling_kwh_th": baseline_sim["cooling_kwh_th"],
            "comfort_compliance_pct": baseline_sim["comfort_compliance_pct"],
            "underheat_kh": baseline_sim["underheat_kh"],
            "overheat_kh": baseline_sim["overheat_kh"],
            "preheat_kwh_th": thermal_flex["preheat_kwh_th"],
            "preheat_hours": thermal_flex["preheat_hours"],
            "coasting_hours": thermal_flex["coasting_hours"],
            "shed_kwh_th": thermal_flex["shed_kwh_th"],
            "energy_balance_reconciled": baseline_sim["energy_balance_reconciled"],
        },
    }
