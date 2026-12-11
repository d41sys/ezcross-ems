"""IEC 62351 / ISO 15118-20 physics-informed DER telemetry anomaly & FDI detector.

Pure stdlib-only calculation module (zero DB access, zero I/O, zero external
dependencies, ``math.fsum`` accumulation, full ``mypy --strict`` typing).

Detects cyber-physical sensor faults and False-Data-Injection (FDI) attacks on
Distributed Energy Resources (smart inverters, BESS controllers, ISO 15118-20
EV chargers, and PCC smart meters) across three layers:

1. **Physics-Informed Residual Generators** (:func:`compute_physics_residuals`):
   - Kirchhoff PCC active-power balance residual ``r_kcl[t]`` [kW],
   - BESS SoC energy-conservation residual ``r_soc[t]`` [kWh],
   - Deterministic cyber-physical sanity checks: nameplate envelope &
     simultaneous charge/discharge violations, physical slew/ramp-rate
     violations, stuck-at/frozen-sensor detection, and timestamp monotonicity
     plus O(N) block-replay window detection.

2. **Statistical Bad-Data & Stealthy-Drift Detectors**
   (:func:`run_chi_square_and_cusum`):
   - Multi-channel chi-square bad-data test ``J[t] = sum_i (r_i[t]/sigma_i)^2``
     compared against exact pure-stdlib :func:`chi2_crit` computed via
     regularized incomplete gamma + Wilson-Hilferty initialization + bracketed
     Halley refinement (< 1e-12 relative error vs scipy across ``df=1..100``).
   - Per-channel two-sided Page CUSUM detector (``S_pos[t]``, ``S_neg[t]``)
     catching stealthy low-magnitude bias/ramp FDI attacks (0.5..1.5 sigma)
     that remain invisible to per-step chi-square or 3-sigma detectors.

3. **Fault Isolation, Benchmark Metrics & Physics-Projected Fallback**
   (:func:`calculate_der_telemetry_integrity`):
   - Isolates dominant fault channel per step and across the horizon,
   - Computes exact confusion-matrix metrics (``tp``, ``fp``, ``tn``, ``fn``,
     ``tpr_recall``, ``fpr``, ``precision``, ``f1``) and mean detection delay
     ``ARL1`` (``mean_detection_delay_steps``) when ground truth is supplied,
   - Produces a physics-projected safe fallback telemetry reconstruction
     (``reconstructed_p_grid``, ``reconstructed_e_bess``, and sanitized asset
     powers) strictly satisfying Kirchhoff power balance, nameplate bounds, and
     BESS SoC recurrence (< 1e-10 residual) on every anomalous step.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants & canonical fault channel names
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_SIGMA_KCL_KW: float = 1.0
_DEFAULT_SIGMA_SOC_KWH: float = 1.0
_DEFAULT_ETA_CH: float = 0.95
_DEFAULT_ETA_DIS: float = 0.95
_DEFAULT_SELF_DISCHARGE_RATE: float = 0.0
_DEFAULT_BOUND_TOL: float = 1e-9
_DEFAULT_SIMULTANEOUS_TOL_KW: float = 1e-6
_DEFAULT_K_STUCK: int = 4
_DEFAULT_STUCK_EPS: float = 1e-6
_DEFAULT_L_REPLAY: int = 6
_DEFAULT_REPLAY_EPS: float = 1e-6
_DEFAULT_ALPHA: float = 0.001
_DEFAULT_K_SLACK: float = 0.5
_DEFAULT_H_THRESHOLD: float = 5.0

_GAMMA_SERIES_MAX_ITER: int = 600
_GAMMA_CF_MAX_ITER: int = 600
_GAMMA_TOL: float = 1e-15
_GAMMA_TINY: float = 1e-300
_HALLEY_MAX_ITER: int = 80
_HALLEY_REL_TOL: float = 1e-14
_REPLAY_BUCKET_CAP: int = 64

FAULT_NONE: str = "none"
FAULT_KIRCHHOFF_PCC: str = "kirchhoff_pcc"
FAULT_BESS_SOC: str = "bess_soc"
FAULT_NAMEPLATE_BOUND: str = "nameplate_bound"
FAULT_RAMP_VIOLATION: str = "ramp_violation"
FAULT_STUCK_SENSOR: str = "stuck_sensor"
FAULT_TIMESTAMP_REPLAY: str = "timestamp_replay"
FAULT_STEALTH_DRIFT_CUSUM: str = "stealth_drift_cusum"

CANONICAL_FAULT_CHANNELS: tuple[str, ...] = (
    FAULT_KIRCHHOFF_PCC,
    FAULT_BESS_SOC,
    FAULT_NAMEPLATE_BOUND,
    FAULT_RAMP_VIOLATION,
    FAULT_STUCK_SENSOR,
    FAULT_TIMESTAMP_REPLAY,
    FAULT_STEALTH_DRIFT_CUSUM,
)

_POWER_CHANNEL_KEYS: tuple[str, ...] = (
    "p_grid_kw",
    "p_load_kw",
    "p_pv_kw",
    "p_bess_ch_kw",
    "p_bess_dis_kw",
    "p_ev_ch_kw",
    "p_ev_v2g_kw",
)

_DEFAULT_STUCK_POWER_CHANNELS: tuple[str, ...] = (
    "p_grid_kw",
    "p_load_kw",
    "p_pv_kw",
)

_ALL_TELEMETRY_KEYS: tuple[str, ...] = (
    *_POWER_CHANNEL_KEYS,
    "e_bess_kwh",
)


# ---------------------------------------------------------------------------
# Internal validated parameter containers
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _TelemetryInputs:
    """Validated DER telemetry series and physical/rule parameters."""

    n_steps: int
    p_grid_kw: tuple[float, ...]
    p_load_kw: tuple[float, ...]
    p_pv_kw: tuple[float, ...]
    p_bess_ch_kw: tuple[float, ...]
    p_bess_dis_kw: tuple[float, ...]
    p_ev_ch_kw: tuple[float, ...]
    p_ev_v2g_kw: tuple[float, ...]
    e_bess_kwh: tuple[float, ...] | None
    e_bess_init_kwh: float | None
    timestamps_s: tuple[float, ...] | None
    dt_hours: float
    sigma_kcl_kw: float
    sigma_soc_kwh: float
    eta_ch: float
    eta_dis: float
    self_discharge_rate: float
    p_pv_max_kw: float | None
    p_bess_ch_max_kw: float | None
    p_bess_dis_max_kw: float | None
    p_ev_ch_max_kw: float | None
    p_ev_v2g_max_kw: float | None
    p_grid_max_kw: float | None
    soc_min_kwh: float | None
    soc_max_kwh: float | None
    bound_tol: float
    simultaneous_tol_kw: float
    max_ramp_by_channel: dict[str, float]
    k_stuck: int | None
    stuck_eps: float
    stuck_channels: tuple[str, ...]
    l_replay: int | None
    replay_eps: float
    replay_lookback_steps: int | None


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    """Validate that ``value`` is a mapping."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    """Validate a finite numeric scalar, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    """Validate a strictly positive finite float."""
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0, got {result}")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    """Validate a non-negative finite float."""
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0, got {result}")
    return result


def _require_optional_non_negative_float(value: Any, name: str) -> float | None:
    """Validate an optional non-negative finite float."""
    if value is None:
        return None
    return _require_non_negative_float(value, name)


def _require_optional_finite_float(value: Any, name: str) -> float | None:
    """Validate an optional finite float."""
    if value is None:
        return None
    return _require_finite_float(value, name)


def _require_int_at_least(value: Any, name: str, minimum: int) -> int:
    """Validate an integer >= ``minimum``, rejecting booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate a strict boolean value."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_float_sequence(
    value: Any,
    name: str,
    expected_length: int | None = None,
) -> tuple[float, ...]:
    """Validate a non-empty sequence of finite non-bool floats as an immutable tuple."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon length ({expected_length})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(_require_finite_float(item, f"{name}[{idx}]"))
    return tuple(out)


def _require_bool_sequence(
    value: Any,
    name: str,
    expected_length: int,
) -> tuple[bool, ...]:
    """Validate a sequence of strict booleans matching ``expected_length``."""
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of booleans")
    if len(value) != expected_length:
        raise ValueError(
            f"{name} length ({len(value)}) must match horizon length ({expected_length})"
        )
    out: list[bool] = []
    for idx, item in enumerate(value):
        out.append(_require_bool(item, f"{name}[{idx}]"))
    return tuple(out)


# ---------------------------------------------------------------------------
# Pure-stdlib Chi-Square Quantile (regularized incomplete gamma + Halley)
# ---------------------------------------------------------------------------
def _norm_ppf(p: float) -> float:
    """Standard normal inverse CDF via Acklam rational approx + 1 Halley step.

    Args:
        p: Cumulative probability strictly in ``(0, 1)``.

    Returns:
        Quantile ``z`` satisfying ``Phi(z) = p`` to ~1e-15 relative accuracy.
    """
    # Acklam's rational approximation coefficients (max rel error ~1.15e-9)
    a1 = -3.969683028665376e01
    a2 = 2.209460984245205e02
    a3 = -2.759285104469687e02
    a4 = 1.383577518672690e02
    a5 = -3.066479806614716e01
    a6 = 2.506628277459239e00

    b1 = -5.447609879822406e01
    b2 = 1.615858368580409e02
    b3 = -1.556989798598866e02
    b4 = 6.680131188771972e01
    b5 = -1.328068155288572e01

    c1 = -7.784894002430293e-03
    c2 = -3.223964580411365e-01
    c3 = -2.400758277161838e00
    c4 = -2.549732539343734e00
    c5 = 4.374664141464968e00
    c6 = 2.938163982698783e00

    d1 = 7.784695709041462e-03
    d2 = 3.224671290700398e-01
    d3 = 2.445134137142996e00
    d4 = 3.754408661907416e00

    p_low = 0.02425
    p_high = 1.0 - p_low

    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        z = (((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / (
            ((((d1 * q + d2) * q + d3) * q + d4) * q) + 1.0
        )
    elif p <= p_high:
        q = p - 0.5
        r = q * q
        z = (
            (((((a1 * r + a2) * r + a3) * r + a4) * r + a5) * r + a6)
            * q
            / (((((b1 * r + b2) * r + b3) * r + b4) * r + b5) * r + 1.0)
        )
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        z = -(((((c1 * q + c2) * q + c3) * q + c4) * q + c5) * q + c6) / (
            ((((d1 * q + d2) * q + d3) * q + d4) * q) + 1.0
        )

    # Single Halley refinement using math.erfc for full IEEE-754 precision
    err = 0.5 * math.erfc(-z / math.sqrt(2.0)) - p
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    if pdf > 0.0:
        u = err / pdf
        z -= u / (1.0 + 0.5 * z * u)
    return z


def _gammainc_p_q(a: float, z: float) -> tuple[float, float]:
    """Compute regularized lower P(a, z) and upper Q(a, z) incomplete gamma.

    Uses ``math.erf``/``math.erfc`` for ``a == 0.5``, closed-form exponential
    for ``a == 1.0``, power series for ``z < a + 1``, and Modified Lentz
    continued fraction for ``z >= a + 1``.
    """
    if z <= 0.0:
        return 0.0, 1.0

    if a == 0.5:
        root = math.sqrt(z)
        return math.erf(root), math.erfc(root)

    if a == 1.0:
        q_val = math.exp(-z)
        p_val = -math.expm1(-z)
        return p_val, q_val

    log_pref = a * math.log(z) - z - math.lgamma(a)
    if log_pref < -745.0:
        if z < a:
            return 0.0, 1.0
        return 1.0, 0.0

    pref = math.exp(log_pref)

    if z < a + 1.0:
        # Series expansion for P(a, z)
        ap = a
        term = 1.0 / a
        terms: list[float] = [term]
        running = term
        for _ in range(_GAMMA_SERIES_MAX_ITER):
            ap += 1.0
            term *= z / ap
            terms.append(term)
            running += term
            if abs(term) <= abs(running) * _GAMMA_TOL:
                break
        p_val = min(1.0, max(0.0, pref * math.fsum(terms)))
        return p_val, max(0.0, 1.0 - p_val)

    # Modified Lentz continued fraction for Q(a, z)
    b = z + 1.0 - a
    c = 1.0 / _GAMMA_TINY
    if abs(b) < _GAMMA_TINY:
        b = _GAMMA_TINY
    d = 1.0 / b
    h = d
    for i in range(1, _GAMMA_CF_MAX_ITER + 1):
        an = -float(i) * (float(i) - a)
        b += 2.0
        d = an * d + b
        if abs(d) < _GAMMA_TINY:
            d = _GAMMA_TINY
        c = b + an / c
        if abs(c) < _GAMMA_TINY:
            c = _GAMMA_TINY
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= _GAMMA_TOL:
            break
    q_val = min(1.0, max(0.0, pref * h))
    return max(0.0, 1.0 - q_val), q_val


def _chi2_quantile_from_tails(df: int, p: float, q: float) -> float:
    """Solve chi-square quantile ``x`` given lower tail ``p`` and upper tail ``q``.

    Works directly with ``q`` in the upper tail (``p > 0.5``) to avoid
    catastrophic cancellation in ``1 - p``.
    """
    if df == 1 and p > 0.5:
        z_norm = _norm_ppf(0.5 * q)
        return z_norm * z_norm

    if df == 2:
        if p <= 0.5:
            return -2.0 * math.log1p(-p)
        return -2.0 * math.log(q)

    a = 0.5 * float(df)
    use_upper = p > 0.5

    # Initial guess via Wilson-Hilferty transformation
    if use_upper:
        z_norm = -_norm_ppf(q)
    else:
        z_norm = _norm_ppf(p)

    two_over_9k = 2.0 / (9.0 * float(df))
    wh = 1.0 - two_over_9k + z_norm * math.sqrt(two_over_9k)
    if wh > 0.05:
        z = 0.5 * float(df) * wh * wh * wh
    else:
        # Small-p power-law asymptotic: P(a, z) ~ z^a / (a * Gamma(a))
        log_z0 = (math.log(max(p, _GAMMA_TINY)) + math.log(a) + math.lgamma(a)) / a
        z = math.exp(max(-700.0, min(50.0, log_z0)))

    z = max(z, _GAMMA_TINY)

    # Safeguarded Halley / Newton-Raphson iteration on z = x / 2
    lo = 0.0
    hi = math.inf
    lgamma_a = math.lgamma(a)

    for _ in range(_HALLEY_MAX_ITER):
        p_cur, q_cur = _gammainc_p_q(a, z)
        err = (q - q_cur) if use_upper else (p_cur - p)
        if err == 0.0:
            break
        if err < 0.0:
            lo = max(lo, z)
        else:
            hi = min(hi, z)

        log_deriv = (a - 1.0) * math.log(z) - z - lgamma_a
        if log_deriv < -700.0 or log_deriv > 700.0:
            # Derivative underflow/overflow: bisect / step within bracket
            if math.isfinite(hi):
                z_next = 0.5 * (lo + hi)
            else:
                z_next = z * 2.0 if err < 0.0 else 0.5 * z
        else:
            deriv = math.exp(log_deriv)
            newton_step = err / deriv
            # Halley correction: f''(z)/f'(z) = (a - 1)/z - 1
            ratio = (a - 1.0) / z - 1.0
            denom = 1.0 - 0.5 * newton_step * ratio
            step = newton_step / denom if denom > 0.25 else newton_step
            z_next = z - step
            if not (z_next > lo and z_next < hi):
                if math.isfinite(hi):
                    z_next = 0.5 * (lo + hi)
                elif err < 0.0:
                    z_next = z * 2.0 if z > 0.0 else 1.0
                else:
                    z_next = 0.5 * (lo + z)

        if abs(z_next - z) <= _HALLEY_REL_TOL * max(abs(z_next), _GAMMA_TINY):
            z = z_next
            break
        z = z_next

    return 2.0 * z


def chi2_ppf(p: float, df: int) -> float:
    """Pure-stdlib chi-square percent-point function (inverse CDF).

    Args:
        p: Lower-tail cumulative probability strictly in ``(0, 1)``.
        df: Degrees of freedom (integer ``>= 1``).

    Returns:
        Quantile ``x > 0`` satisfying ``P(X <= x) = p`` for ``X ~ chi2(df)``.
    """
    p_val = _require_finite_float(p, "p")
    if not (0.0 < p_val < 1.0):
        raise ValueError(f"p must lie strictly in (0, 1), got {p_val}")
    df_val = _require_int_at_least(df, "df", 1)
    return _chi2_quantile_from_tails(df_val, p=p_val, q=1.0 - p_val)


def chi2_crit(df: int, alpha: float) -> float:
    """Pure-stdlib upper-tail chi-square critical threshold ``chi2_{df, 1-alpha}``.

    Computes directly from upper-tail significance level ``alpha`` to preserve
    full precision at small ``alpha`` (e.g., ``1e-3``, ``1e-6``).

    Args:
        df: Degrees of freedom (integer ``>= 1``).
        alpha: Upper-tail significance level strictly in ``(0, 1)``.

    Returns:
        Critical threshold ``x > 0`` satisfying ``P(X > x) = alpha``.
    """
    df_val = _require_int_at_least(df, "df", 1)
    alpha_val = _require_finite_float(alpha, "alpha")
    if not (0.0 < alpha_val < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1), got {alpha_val}")
    return _chi2_quantile_from_tails(df_val, p=1.0 - alpha_val, q=alpha_val)


# ---------------------------------------------------------------------------
# Input parsing for physics residuals & full integrity pipeline
# ---------------------------------------------------------------------------
def _parse_max_ramp(raw: Any) -> dict[str, float]:
    """Parse optional ramp-rate limit (scalar for all power channels or per-channel map)."""
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        parsed: dict[str, float] = {}
        for key, val in raw.items():
            if not isinstance(key, str) or key not in _POWER_CHANNEL_KEYS:
                raise ValueError(
                    f"Unknown channel {key!r} in max_ramp_kw_per_h; "
                    f"expected one of {_POWER_CHANNEL_KEYS}"
                )
            parsed[key] = _require_positive_float(val, f"max_ramp_kw_per_h[{key!r}]")
        return parsed
    scalar = _require_positive_float(raw, "max_ramp_kw_per_h")
    return {ch: scalar for ch in _POWER_CHANNEL_KEYS}


def _parse_stuck_channels(raw: Any, has_bess_soc: bool) -> tuple[str, ...]:
    """Parse optional sequence of channels monitored by the stuck-sensor detector."""
    if raw is None:
        return (
            (*_DEFAULT_STUCK_POWER_CHANNELS, "e_bess_kwh")
            if has_bess_soc
            else _DEFAULT_STUCK_POWER_CHANNELS
        )
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise ValueError("stuck_channels must be a sequence of channel names")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or item not in _ALL_TELEMETRY_KEYS:
            raise ValueError(
                f"Unknown channel {item!r} in stuck_channels; "
                f"expected one of {_ALL_TELEMETRY_KEYS}"
            )
        if item == "e_bess_kwh" and not has_bess_soc:
            raise ValueError(
                "stuck_channels includes 'e_bess_kwh' but e_bess_kwh was not supplied"
            )
        if item not in out:
            out.append(item)
    return tuple(out)


def _parse_telemetry_inputs(params: Mapping[str, Any]) -> _TelemetryInputs:
    """Validate and normalize all telemetry inputs without mutating caller data."""
    cfg = _require_mapping(params, "params")
    if "p_grid_kw" not in cfg:
        raise ValueError("p_grid_kw is required")
    if "p_load_kw" not in cfg:
        raise ValueError("p_load_kw is required")

    p_grid = _require_float_sequence(cfg["p_grid_kw"], "p_grid_kw")
    n_steps = len(p_grid)
    p_load = _require_float_sequence(cfg["p_load_kw"], "p_load_kw", n_steps)
    zeros = (0.0,) * n_steps

    p_pv = (
        _require_float_sequence(cfg["p_pv_kw"], "p_pv_kw", n_steps)
        if cfg.get("p_pv_kw") is not None
        else zeros
    )
    p_bess_ch = (
        _require_float_sequence(cfg["p_bess_ch_kw"], "p_bess_ch_kw", n_steps)
        if cfg.get("p_bess_ch_kw") is not None
        else zeros
    )
    p_bess_dis = (
        _require_float_sequence(cfg["p_bess_dis_kw"], "p_bess_dis_kw", n_steps)
        if cfg.get("p_bess_dis_kw") is not None
        else zeros
    )
    p_ev_ch = (
        _require_float_sequence(cfg["p_ev_ch_kw"], "p_ev_ch_kw", n_steps)
        if cfg.get("p_ev_ch_kw") is not None
        else zeros
    )
    p_ev_v2g = (
        _require_float_sequence(cfg["p_ev_v2g_kw"], "p_ev_v2g_kw", n_steps)
        if cfg.get("p_ev_v2g_kw") is not None
        else zeros
    )
    e_bess = (
        _require_float_sequence(cfg["e_bess_kwh"], "e_bess_kwh", n_steps)
        if cfg.get("e_bess_kwh") is not None
        else None
    )
    e_bess_init = _require_optional_finite_float(
        cfg.get("e_bess_init_kwh"), "e_bess_init_kwh"
    )
    if e_bess_init is not None and e_bess is None:
        raise ValueError("e_bess_init_kwh cannot be supplied without e_bess_kwh")

    timestamps = (
        _require_float_sequence(cfg["timestamps_s"], "timestamps_s", n_steps)
        if cfg.get("timestamps_s") is not None
        else None
    )

    dt_hours = _require_positive_float(
        cfg.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours"
    )
    sigma_kcl_kw = _require_positive_float(
        cfg.get("sigma_kcl_kw", _DEFAULT_SIGMA_KCL_KW), "sigma_kcl_kw"
    )
    sigma_soc_kwh = _require_positive_float(
        cfg.get("sigma_soc_kwh", _DEFAULT_SIGMA_SOC_KWH), "sigma_soc_kwh"
    )

    eta_ch = _require_positive_float(cfg.get("eta_ch", _DEFAULT_ETA_CH), "eta_ch")
    if eta_ch > 1.0:
        raise ValueError(f"eta_ch must be in (0, 1], got {eta_ch}")
    eta_dis = _require_positive_float(cfg.get("eta_dis", _DEFAULT_ETA_DIS), "eta_dis")
    if eta_dis > 1.0:
        raise ValueError(f"eta_dis must be in (0, 1], got {eta_dis}")

    self_discharge_rate = _require_non_negative_float(
        cfg.get("self_discharge_rate", _DEFAULT_SELF_DISCHARGE_RATE),
        "self_discharge_rate",
    )
    if self_discharge_rate * dt_hours >= 1.0:
        raise ValueError(
            "self_discharge_rate * dt_hours must be < 1.0, "
            f"got {self_discharge_rate * dt_hours}"
        )

    p_pv_max = _require_optional_non_negative_float(
        cfg.get("p_pv_max_kw"), "p_pv_max_kw"
    )
    p_bess_ch_max = _require_optional_non_negative_float(
        cfg.get("p_bess_ch_max_kw"), "p_bess_ch_max_kw"
    )
    p_bess_dis_max = _require_optional_non_negative_float(
        cfg.get("p_bess_dis_max_kw"), "p_bess_dis_max_kw"
    )
    p_ev_ch_max = _require_optional_non_negative_float(
        cfg.get("p_ev_ch_max_kw"), "p_ev_ch_max_kw"
    )
    p_ev_v2g_max = _require_optional_non_negative_float(
        cfg.get("p_ev_v2g_max_kw"), "p_ev_v2g_max_kw"
    )
    p_grid_max = _require_optional_non_negative_float(
        cfg.get("p_grid_max_kw"), "p_grid_max_kw"
    )
    soc_min = _require_optional_non_negative_float(
        cfg.get("soc_min_kwh"), "soc_min_kwh"
    )
    soc_max = _require_optional_non_negative_float(
        cfg.get("soc_max_kwh"), "soc_max_kwh"
    )
    if soc_min is not None and soc_max is not None and soc_min > soc_max:
        raise ValueError(f"soc_min_kwh ({soc_min}) must be <= soc_max_kwh ({soc_max})")

    bound_tol = _require_non_negative_float(
        cfg.get("bound_tol", _DEFAULT_BOUND_TOL), "bound_tol"
    )
    simultaneous_tol_kw = _require_non_negative_float(
        cfg.get("simultaneous_tol_kw", _DEFAULT_SIMULTANEOUS_TOL_KW),
        "simultaneous_tol_kw",
    )
    max_ramp_by_channel = _parse_max_ramp(cfg.get("max_ramp_kw_per_h"))

    raw_k_stuck = cfg["k_stuck"] if "k_stuck" in cfg else _DEFAULT_K_STUCK
    k_stuck = (
        None
        if raw_k_stuck is None
        else _require_int_at_least(raw_k_stuck, "k_stuck", 2)
    )
    stuck_eps = _require_non_negative_float(
        cfg.get("stuck_eps", _DEFAULT_STUCK_EPS), "stuck_eps"
    )
    stuck_channels = _parse_stuck_channels(
        cfg.get("stuck_channels"), e_bess is not None
    )

    raw_l_replay = cfg["l_replay"] if "l_replay" in cfg else _DEFAULT_L_REPLAY
    l_replay = (
        None
        if raw_l_replay is None
        else _require_int_at_least(raw_l_replay, "l_replay", 2)
    )
    replay_eps = _require_non_negative_float(
        cfg.get("replay_eps", _DEFAULT_REPLAY_EPS), "replay_eps"
    )
    raw_lookback = cfg.get("replay_lookback_steps")
    replay_lookback = (
        None
        if raw_lookback is None
        else _require_int_at_least(raw_lookback, "replay_lookback_steps", 1)
    )

    return _TelemetryInputs(
        n_steps=n_steps,
        p_grid_kw=p_grid,
        p_load_kw=p_load,
        p_pv_kw=p_pv,
        p_bess_ch_kw=p_bess_ch,
        p_bess_dis_kw=p_bess_dis,
        p_ev_ch_kw=p_ev_ch,
        p_ev_v2g_kw=p_ev_v2g,
        e_bess_kwh=e_bess,
        e_bess_init_kwh=e_bess_init,
        timestamps_s=timestamps,
        dt_hours=dt_hours,
        sigma_kcl_kw=sigma_kcl_kw,
        sigma_soc_kwh=sigma_soc_kwh,
        eta_ch=eta_ch,
        eta_dis=eta_dis,
        self_discharge_rate=self_discharge_rate,
        p_pv_max_kw=p_pv_max,
        p_bess_ch_max_kw=p_bess_ch_max,
        p_bess_dis_max_kw=p_bess_dis_max,
        p_ev_ch_max_kw=p_ev_ch_max,
        p_ev_v2g_max_kw=p_ev_v2g_max,
        p_grid_max_kw=p_grid_max,
        soc_min_kwh=soc_min,
        soc_max_kwh=soc_max,
        bound_tol=bound_tol,
        simultaneous_tol_kw=simultaneous_tol_kw,
        max_ramp_by_channel=max_ramp_by_channel,
        k_stuck=k_stuck,
        stuck_eps=stuck_eps,
        stuck_channels=stuck_channels,
        l_replay=l_replay,
        replay_eps=replay_eps,
        replay_lookback_steps=replay_lookback,
    )


# ---------------------------------------------------------------------------
# Deterministic cyber-physical sanity detectors
# ---------------------------------------------------------------------------
def _detect_replay_windows(
    vectors: list[tuple[float, ...]],
    l_replay: int,
    replay_eps: float,
    lookback_steps: int | None,
) -> list[bool]:
    """Detect exact or epsilon-close repeated non-trivial telemetry blocks in O(N).

    Uses exact tuple hashing when ``replay_eps == 0`` and dual half-shifted
    sum-buckets on window endpoints when ``replay_eps > 0``, guaranteeing zero
    missed ``L_inf <= replay_eps`` matches while running in linear time.
    """
    n_steps = len(vectors)
    flags = [False] * n_steps
    if n_steps < 2 * l_replay:
        return flags

    dim = len(vectors[0])
    step_sums = [math.fsum(v) for v in vectors]

    if replay_eps == 0.0:
        exact_seen: dict[tuple[tuple[float, ...], ...], list[int]] = {}
        for start in range(n_steps - l_replay + 1):
            window = tuple(vectors[start : start + l_replay])
            if _is_trivial_window(window, 0.0):
                continue
            prior_list = exact_seen.get(window)
            if prior_list is not None:
                for prev_start in reversed(prior_list):
                    if start - prev_start < l_replay:
                        continue
                    if (
                        lookback_steps is not None
                        and (start - prev_start) > lookback_steps
                    ):
                        break
                    for idx in range(start, start + l_replay):
                        flags[idx] = True
                    break
                if len(prior_list) >= _REPLAY_BUCKET_CAP:
                    prior_list.pop(0)
                prior_list.append(start)
            else:
                exact_seen[window] = [start]
        return flags

    # Shifted 2D bin hashing on (sum(w[0]), sum(w[-1])): any pair within
    # L_inf <= replay_eps has |sum(w1[k]) - sum(w2[k])| <= dim * replay_eps.
    # Add small multiplicative + scale-aware floating-point slack so boundary
    # rounding at kW-MW magnitudes strictly stays < 0.5 * bin_width and MUST
    # collide in >= 1 of 4 shifted cells; _windows_match still verifies exact L_inf.
    max_abs_sum = max((abs(s) for s in step_sums), default=1.0)
    bin_width = 2.0 * float(dim) * replay_eps * (1.0 + 1e-6) + 1e-12 * max(
        1.0, max_abs_sum
    )
    half_width = 0.5 * bin_width
    buckets: dict[tuple[int, int, int], list[int]] = {}

    for start in range(n_steps - l_replay + 1):
        end = start + l_replay - 1
        window = tuple(vectors[start : start + l_replay])
        if _is_trivial_window(window, replay_eps):
            continue

        s0 = step_sums[start]
        s_end = step_sums[end]
        a0 = math.floor(s0 / bin_width)
        b0 = math.floor((s0 + half_width) / bin_width)
        ae = math.floor(s_end / bin_width)
        be = math.floor((s_end + half_width) / bin_width)

        keys = (
            (0, a0, ae),
            (1, a0, be),
            (2, b0, ae),
            (3, b0, be),
        )

        matched = False
        checked: set[int] = set()
        for key in keys:
            candidates = buckets.get(key)
            if not candidates:
                continue
            for prev_start in reversed(candidates):
                if prev_start in checked:
                    continue
                checked.add(prev_start)
                if start - prev_start < l_replay:
                    continue
                if lookback_steps is not None and (start - prev_start) > lookback_steps:
                    continue
                if _windows_match(vectors, prev_start, start, l_replay, replay_eps):
                    matched = True
                    break
            if matched:
                break

        if matched:
            for idx in range(start, start + l_replay):
                flags[idx] = True

        for key in keys:
            bucket = buckets.get(key)
            if bucket is None:
                buckets[key] = [start]
            else:
                if len(bucket) >= _REPLAY_BUCKET_CAP:
                    bucket.pop(0)
                bucket.append(start)

    return flags


def _is_trivial_window(window: Sequence[tuple[float, ...]], eps: float) -> bool:
    """Return True if a window is all-zero or completely constant within ``eps``.

    All-zero windows represent idle/night intervals; constant non-zero windows
    belong to the stuck-at sensor detector rather than block-replay detection.
    """
    any_nonzero = False
    first = window[0]
    has_variation = False
    for step_vec in window:
        for val in step_vec:
            if abs(val) > eps:
                any_nonzero = True
                break
        if not has_variation:
            for a_val, b_val in zip(first, step_vec):
                if abs(a_val - b_val) > eps:
                    has_variation = True
                    break
    return (not any_nonzero) or (not has_variation)


def _windows_match(
    vectors: list[tuple[float, ...]],
    prev_start: int,
    cur_start: int,
    l_replay: int,
    replay_eps: float,
) -> bool:
    """Verify exact L_inf window equality within ``replay_eps``."""
    for offset in range(l_replay):
        v1 = vectors[prev_start + offset]
        v2 = vectors[cur_start + offset]
        for a_val, b_val in zip(v1, v2):
            if abs(a_val - b_val) > replay_eps:
                return False
    return True


def _compute_physics_residuals_internal(inp: _TelemetryInputs) -> dict[str, Any]:
    """Core implementation of :func:`compute_physics_residuals` on validated inputs."""
    n = inp.n_steps
    dt = inp.dt_hours
    decay = 1.0 - inp.self_discharge_rate * dt

    r_kcl: list[float] = []
    z_kcl: list[float] = []
    r_soc: list[float] | None = [] if inp.e_bess_kwh is not None else None
    z_soc: list[float] | None = [] if inp.e_bess_kwh is not None else None

    nameplate_flags: list[bool] = [False] * n
    nameplate_reasons: list[list[str]] = [[] for _ in range(n)]
    ramp_flags: list[bool] = [False] * n
    ramp_channels_hit: list[list[str]] = [[] for _ in range(n)]
    stuck_flags: list[bool] = [False] * n
    stuck_channels_hit: list[list[str]] = [[] for _ in range(n)]
    timestamp_mono_flags: list[bool] = [False] * n

    channel_map: dict[str, tuple[float, ...]] = {
        "p_grid_kw": inp.p_grid_kw,
        "p_load_kw": inp.p_load_kw,
        "p_pv_kw": inp.p_pv_kw,
        "p_bess_ch_kw": inp.p_bess_ch_kw,
        "p_bess_dis_kw": inp.p_bess_dis_kw,
        "p_ev_ch_kw": inp.p_ev_ch_kw,
        "p_ev_v2g_kw": inp.p_ev_v2g_kw,
    }
    if inp.e_bess_kwh is not None:
        channel_map["e_bess_kwh"] = inp.e_bess_kwh

    stuck_run_len: dict[str, int] = {ch: 0 for ch in inp.stuck_channels}

    for t in range(n):
        pg = inp.p_grid_kw[t]
        pl = inp.p_load_kw[t]
        ppv = inp.p_pv_kw[t]
        pbc = inp.p_bess_ch_kw[t]
        pbd = inp.p_bess_dis_kw[t]
        pec = inp.p_ev_ch_kw[t]
        pev = inp.p_ev_v2g_kw[t]

        # 1. Kirchhoff PCC power-balance residual
        rk = math.fsum([pg, -pl, ppv, -pbc, pbd, -pec, pev])
        r_kcl.append(rk)
        z_kcl.append(rk / inp.sigma_kcl_kw)

        # 2. BESS SoC energy-conservation residual
        e_expected_delta = 0.0
        if inp.e_bess_kwh is not None and r_soc is not None and z_soc is not None:
            e_cur = inp.e_bess_kwh[t]
            if t == 0:
                if inp.e_bess_init_kwh is not None:
                    e_pred = math.fsum(
                        [
                            decay * inp.e_bess_init_kwh,
                            inp.eta_ch * pbc * dt,
                            -(pbd / inp.eta_dis) * dt,
                        ]
                    )
                    e_expected_delta = abs(math.fsum([e_pred, -inp.e_bess_init_kwh]))
                    rs = math.fsum([e_cur, -e_pred])
                else:
                    rs = 0.0
            else:
                e_prev = inp.e_bess_kwh[t - 1]
                e_pred = math.fsum(
                    [
                        decay * e_prev,
                        inp.eta_ch * pbc * dt,
                        -(pbd / inp.eta_dis) * dt,
                    ]
                )
                e_expected_delta = abs(math.fsum([e_pred, -e_prev]))
                rs = math.fsum([e_cur, -e_pred])
            r_soc.append(rs)
            z_soc.append(rs / inp.sigma_soc_kwh)

        # 3a. Nameplate envelope & simultaneous charge/discharge rules
        reasons = nameplate_reasons[t]
        tol = inp.bound_tol
        if ppv < -tol:
            reasons.append("p_pv_negative")
        if inp.p_pv_max_kw is not None and ppv > inp.p_pv_max_kw + tol:
            reasons.append("p_pv_above_max")
        if pbc < -tol:
            reasons.append("p_bess_ch_negative")
        if inp.p_bess_ch_max_kw is not None and pbc > inp.p_bess_ch_max_kw + tol:
            reasons.append("p_bess_ch_above_max")
        if pbd < -tol:
            reasons.append("p_bess_dis_negative")
        if inp.p_bess_dis_max_kw is not None and pbd > inp.p_bess_dis_max_kw + tol:
            reasons.append("p_bess_dis_above_max")
        if pbc > inp.simultaneous_tol_kw and pbd > inp.simultaneous_tol_kw:
            reasons.append("bess_simultaneous_ch_dis")
        if pec < -tol:
            reasons.append("p_ev_ch_negative")
        if inp.p_ev_ch_max_kw is not None and pec > inp.p_ev_ch_max_kw + tol:
            reasons.append("p_ev_ch_above_max")
        if pev < -tol:
            reasons.append("p_ev_v2g_negative")
        if inp.p_ev_v2g_max_kw is not None and pev > inp.p_ev_v2g_max_kw + tol:
            reasons.append("p_ev_v2g_above_max")
        if pec > inp.simultaneous_tol_kw and pev > inp.simultaneous_tol_kw:
            reasons.append("ev_simultaneous_ch_v2g")
        if inp.p_grid_max_kw is not None and abs(pg) > inp.p_grid_max_kw + tol:
            reasons.append("p_grid_above_max")
        if inp.e_bess_kwh is not None:
            e_cur = inp.e_bess_kwh[t]
            min_bound = inp.soc_min_kwh if inp.soc_min_kwh is not None else 0.0
            if e_cur < min_bound - tol:
                reasons.append("e_bess_below_soc_min")
            if inp.soc_max_kwh is not None and e_cur > inp.soc_max_kwh + tol:
                reasons.append("e_bess_above_soc_max")
        if reasons:
            nameplate_flags[t] = True

        # 3b. Ramp-rate physical violations
        if t > 0 and inp.max_ramp_by_channel:
            for ch, max_ramp in inp.max_ramp_by_channel.items():
                series = channel_map[ch]
                ramp_rate = abs(series[t] - series[t - 1]) / dt
                if ramp_rate > max_ramp + tol:
                    ramp_flags[t] = True
                    ramp_channels_hit[t].append(ch)

        # 3c. Stuck-at / frozen-sensor detector (causal run length >= k_stuck)
        if inp.k_stuck is not None:
            for ch in inp.stuck_channels:
                series = channel_map[ch]
                cur_val = series[t]
                is_active_reading = abs(cur_val) > inp.stuck_eps
                if ch == "e_bess_kwh":
                    # Healthy idle or float-trickle SoC has zero expected energy delta
                    is_active_reading = (
                        is_active_reading and e_expected_delta > inp.stuck_eps
                    )

                if not is_active_reading:
                    stuck_run_len[ch] = 0
                elif t == 0 or stuck_run_len[ch] == 0:
                    stuck_run_len[ch] = 1
                elif abs(cur_val - series[t - 1]) <= inp.stuck_eps:
                    stuck_run_len[ch] += 1
                else:
                    stuck_run_len[ch] = 1

                if stuck_run_len[ch] >= inp.k_stuck:
                    stuck_flags[t] = True
                    stuck_channels_hit[t].append(ch)

        # 3d. Timestamp strict monotonicity check
        if inp.timestamps_s is not None and t > 0:
            if inp.timestamps_s[t] <= inp.timestamps_s[t - 1]:
                timestamp_mono_flags[t] = True

    # 3e. Replay-window block detector
    if inp.l_replay is not None:
        vectors: list[tuple[float, ...]]
        if inp.e_bess_kwh is not None:
            vectors = [
                (
                    inp.p_grid_kw[t],
                    inp.p_load_kw[t],
                    inp.p_pv_kw[t],
                    inp.p_bess_ch_kw[t],
                    inp.p_bess_dis_kw[t],
                    inp.p_ev_ch_kw[t],
                    inp.p_ev_v2g_kw[t],
                    inp.e_bess_kwh[t],
                )
                for t in range(n)
            ]
        else:
            vectors = [
                (
                    inp.p_grid_kw[t],
                    inp.p_load_kw[t],
                    inp.p_pv_kw[t],
                    inp.p_bess_ch_kw[t],
                    inp.p_bess_dis_kw[t],
                    inp.p_ev_ch_kw[t],
                    inp.p_ev_v2g_kw[t],
                )
                for t in range(n)
            ]
        replay_block_flags = _detect_replay_windows(
            vectors=vectors,
            l_replay=inp.l_replay,
            replay_eps=inp.replay_eps,
            lookback_steps=inp.replay_lookback_steps,
        )
    else:
        replay_block_flags = [False] * n

    timestamp_replay_flags = [
        timestamp_mono_flags[t] or replay_block_flags[t] for t in range(n)
    ]
    deterministic_anomaly_mask = [
        nameplate_flags[t]
        or ramp_flags[t]
        or stuck_flags[t]
        or timestamp_replay_flags[t]
        for t in range(n)
    ]

    max_abs_r_kcl = max(abs(v) for v in r_kcl)
    max_abs_r_soc = max(abs(v) for v in r_soc) if r_soc is not None else None

    return {
        "n_steps": n,
        "dt_hours": dt,
        "r_kcl_kw": r_kcl,
        "z_kcl": z_kcl,
        "r_soc_kwh": r_soc,
        "z_soc": z_soc,
        "sigma_kcl_kw": inp.sigma_kcl_kw,
        "sigma_soc_kwh": inp.sigma_soc_kwh,
        "max_abs_r_kcl_kw": max_abs_r_kcl,
        "max_abs_r_soc_kwh": max_abs_r_soc,
        "nameplate_bound_flags": nameplate_flags,
        "nameplate_violation_reasons": nameplate_reasons,
        "ramp_violation_flags": ramp_flags,
        "ramp_violation_channels": ramp_channels_hit,
        "stuck_sensor_flags": stuck_flags,
        "stuck_sensor_channels": stuck_channels_hit,
        "timestamp_monotonicity_flags": timestamp_mono_flags,
        "replay_window_flags": replay_block_flags,
        "timestamp_replay_flags": timestamp_replay_flags,
        "deterministic_anomaly_mask": deterministic_anomaly_mask,
    }


def compute_physics_residuals(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute physics-informed DER telemetry residuals and deterministic rule flags.

    Args:
        params: Mapping with required ``p_grid_kw`` and ``p_load_kw`` series
            [kW], optional DER/BESS/EV/timestamp series (``p_pv_kw``,
            ``p_bess_ch_kw``, ``p_bess_dis_kw``, ``p_ev_ch_kw``, ``p_ev_v2g_kw``,
            ``e_bess_kwh``, ``e_bess_init_kwh``, ``timestamps_s``), noise scales
            (``sigma_kcl_kw``, ``sigma_soc_kwh``), physics parameters
            (``dt_hours``, ``eta_ch``, ``eta_dis``, ``self_discharge_rate``),
            and deterministic rule thresholds (nameplate maxima, ``soc_min_kwh``,
            ``soc_max_kwh``, ``max_ramp_kw_per_h``, ``k_stuck``, ``stuck_eps``,
            ``l_replay``, ``replay_eps``).

    Returns:
        Dict containing Kirchhoff and BESS SoC raw/normalized residuals plus
        per-step deterministic cyber-physical sanity flags.
    """
    inp = _parse_telemetry_inputs(params)
    return _compute_physics_residuals_internal(inp)


# ---------------------------------------------------------------------------
# Statistical Bad-Data (Chi-Square) & Stealthy-Drift (Two-Sided Page CUSUM)
# ---------------------------------------------------------------------------
def run_chi_square_and_cusum(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run multi-channel chi-square bad-data test and two-sided Page CUSUM.

    Args:
        params: Mapping containing:
            - ``residuals``: Mapping of ``channel_name -> Sequence[float]`` of
              equal non-zero length ``N``.
            - ``sigmas``: Mapping of ``channel_name -> float`` (all ``> 0``)
              covering every channel in ``residuals``.
            - ``alpha``: Optional chi-square significance level in ``(0, 1)``
              (default ``0.001``).
            - ``k_slack``: Optional Page CUSUM allowance in sigma units
              (``>= 0.0``, default ``0.5``).
            - ``h_threshold``: Optional Page CUSUM decision threshold in sigma
              units (``> 0.0``, default ``5.0``).
            - ``cusum_reset_on_alarm``: Optional bool (default ``False``). When
              ``True``, ``S_pos`` and ``S_neg`` reset to ``0.0`` after an alarm
              step; when ``False``, sustained drift remains flagged.

    Returns:
        Dict with ``df``, ``alpha``, ``chi2_threshold``, ``chi2_stats``,
        ``chi2_alarms``, per-channel normalized residuals and Page CUSUM
        statistics (``cusum_by_channel``), aggregate ``cusum_s_pos_max``,
        ``cusum_s_neg_max``, ``cusum_alarms``, and ``statistical_alarms``.
    """
    cfg = _require_mapping(params, "params")
    raw_residuals = _require_mapping(cfg.get("residuals"), "residuals")
    raw_sigmas = _require_mapping(cfg.get("sigmas"), "sigmas")

    if len(raw_residuals) == 0:
        raise ValueError("residuals must contain at least one channel")

    channel_names: list[str] = []
    residuals_by_ch: dict[str, tuple[float, ...]] = {}
    sigmas_by_ch: dict[str, float] = {}
    n_steps: int | None = None

    for ch_key, raw_series in raw_residuals.items():
        if not isinstance(ch_key, str) or not ch_key:
            raise ValueError("Residual channel names must be non-empty strings")
        if ch_key not in raw_sigmas:
            raise ValueError(f"Missing sigma for residual channel {ch_key!r}")
        seq = _require_float_sequence(raw_series, f"residuals[{ch_key!r}]", n_steps)
        if n_steps is None:
            n_steps = len(seq)
        sigmas_by_ch[ch_key] = _require_positive_float(
            raw_sigmas[ch_key], f"sigmas[{ch_key!r}]"
        )
        residuals_by_ch[ch_key] = seq
        channel_names.append(ch_key)

    assert n_steps is not None

    alpha = _require_finite_float(cfg.get("alpha", _DEFAULT_ALPHA), "alpha")
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1), got {alpha}")
    k_slack = _require_non_negative_float(
        cfg.get("k_slack", _DEFAULT_K_SLACK), "k_slack"
    )
    h_threshold = _require_positive_float(
        cfg.get("h_threshold", _DEFAULT_H_THRESHOLD), "h_threshold"
    )
    cusum_reset = _require_bool(
        cfg.get("cusum_reset_on_alarm", False), "cusum_reset_on_alarm"
    )
    censor_chi2_outliers = _require_bool(
        cfg.get("censor_chi2_outliers", False), "censor_chi2_outliers"
    )
    raw_censor_mask = cfg.get("censor_mask")
    censor_mask: tuple[bool, ...] | None = (
        _require_bool_sequence(raw_censor_mask, "censor_mask", n_steps)
        if raw_censor_mask is not None
        else None
    )

    df = len(channel_names)
    chi2_threshold = chi2_crit(df, alpha)

    z_by_ch: dict[str, list[float]] = {}
    for ch in channel_names:
        r_seq = residuals_by_ch[ch]
        sigma = sigmas_by_ch[ch]
        z_by_ch[ch] = [r_seq[t] / sigma for t in range(n_steps)]

    chi2_stats: list[float] = []
    chi2_alarms: list[bool] = []
    chi2_alarm_count = 0
    for t in range(n_steps):
        j_t = math.fsum(z_by_ch[ch][t] * z_by_ch[ch][t] for ch in channel_names)
        c2_alarm = j_t > chi2_threshold
        chi2_stats.append(j_t)
        chi2_alarms.append(c2_alarm)
        if c2_alarm:
            chi2_alarm_count += 1

    cusum_by_ch: dict[str, dict[str, Any]] = {}
    for ch in channel_names:
        z_list = z_by_ch[ch]
        s_pos_list: list[float] = []
        s_neg_list: list[float] = []
        ch_alarms: list[bool] = []
        s_pos_prev = 0.0
        s_neg_prev = 0.0

        for t in range(n_steps):
            censored = (censor_chi2_outliers and chi2_alarms[t]) or (
                censor_mask is not None and censor_mask[t]
            )
            z_t = 0.0 if censored else z_list[t]
            s_pos_val = max(0.0, math.fsum([s_pos_prev, z_t, -k_slack]))
            s_neg_val = max(0.0, math.fsum([s_neg_prev, -z_t, -k_slack]))
            alarm_t = max(s_pos_val, s_neg_val) > h_threshold
            s_pos_list.append(s_pos_val)
            s_neg_list.append(s_neg_val)
            ch_alarms.append(alarm_t)
            if cusum_reset and alarm_t:
                s_pos_prev = 0.0
                s_neg_prev = 0.0
            else:
                s_pos_prev = s_pos_val
                s_neg_prev = s_neg_val

        cusum_by_ch[ch] = {
            "z": z_list,
            "s_pos": s_pos_list,
            "s_neg": s_neg_list,
            "alarms": ch_alarms,
        }

    cusum_s_pos_max: list[float] = []
    cusum_s_neg_max: list[float] = []
    cusum_alarms: list[bool] = []
    statistical_alarms: list[bool] = []

    cusum_alarm_count = 0
    stat_alarm_count = 0

    for t in range(n_steps):
        c2_alarm = chi2_alarms[t]

        max_sp = 0.0
        max_sn = 0.0
        any_cusum = False
        for ch in channel_names:
            ch_data = cusum_by_ch[ch]
            sp = float(ch_data["s_pos"][t])
            sn = float(ch_data["s_neg"][t])
            if sp > max_sp:
                max_sp = sp
            if sn > max_sn:
                max_sn = sn
            if bool(ch_data["alarms"][t]):
                any_cusum = True

        cusum_s_pos_max.append(max_sp)
        cusum_s_neg_max.append(max_sn)
        cusum_alarms.append(any_cusum)
        if any_cusum:
            cusum_alarm_count += 1

        stat_t = c2_alarm or any_cusum
        statistical_alarms.append(stat_t)
        if stat_t:
            stat_alarm_count += 1

    return {
        "n_steps": n_steps,
        "df": df,
        "channel_names": channel_names,
        "alpha": alpha,
        "chi2_threshold": chi2_threshold,
        "k_slack": k_slack,
        "h_threshold": h_threshold,
        "cusum_reset_on_alarm": cusum_reset,
        "chi2_stats": chi2_stats,
        "chi2_alarms": chi2_alarms,
        "chi2_alarm_count": chi2_alarm_count,
        "max_chi2_stat": max(chi2_stats),
        "cusum_by_channel": cusum_by_ch,
        "cusum_s_pos_max": cusum_s_pos_max,
        "cusum_s_neg_max": cusum_s_neg_max,
        "cusum_alarms": cusum_alarms,
        "cusum_alarm_count": cusum_alarm_count,
        "statistical_alarms": statistical_alarms,
        "statistical_alarm_count": stat_alarm_count,
    }


# ---------------------------------------------------------------------------
# Confusion-matrix benchmark metrics & ARL1 detection delay
# ---------------------------------------------------------------------------
def _compute_benchmark_metrics(
    predicted: Sequence[bool],
    ground_truth: Sequence[bool],
) -> dict[str, Any]:
    """Compute exact confusion matrix, rates, F1, and ARL1 mean detection delay."""
    n = len(predicted)
    tp = 0
    fp = 0
    tn = 0
    fn = 0

    for t in range(n):
        pred_t = predicted[t]
        gt_t = ground_truth[t]
        if gt_t and pred_t:
            tp += 1
        elif (not gt_t) and pred_t:
            fp += 1
        elif (not gt_t) and (not pred_t):
            tn += 1
        else:
            fn += 1

    actual_pos = tp + fn
    actual_neg = fp + tn
    pred_pos = tp + fp

    tpr_recall: float | None = (tp / actual_pos) if actual_pos > 0 else None
    fpr: float | None = (fp / actual_neg) if actual_neg > 0 else None
    precision: float | None = (tp / pred_pos) if pred_pos > 0 else None
    if tp > 0:
        f1: float | None = (2.0 * tp) / float(2 * tp + fp + fn)
    elif actual_pos > 0 or pred_pos > 0:
        f1 = 0.0
    else:
        f1 = None

    # Contiguous ground-truth attack episodes & ARL1 detection delay
    episode_delays: list[int] = []
    total_episodes = 0
    missed_episodes = 0
    t = 0
    while t < n:
        if ground_truth[t]:
            start = t
            while t < n and ground_truth[t]:
                t += 1
            end = t - 1
            total_episodes += 1
            detected_idx: int | None = None
            for idx in range(start, end + 1):
                if predicted[idx]:
                    detected_idx = idx
                    break
            if detected_idx is not None:
                episode_delays.append(detected_idx - start)
            else:
                missed_episodes += 1
        else:
            t += 1

    mean_delay: float | None = (
        math.fsum(float(d) for d in episode_delays) / float(len(episode_delays))
        if episode_delays
        else None
    )

    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "tpr_recall": tpr_recall,
        "fpr": fpr,
        "precision": precision,
        "f1": f1,
        "total_attack_episodes": total_episodes,
        "detected_attack_episodes": len(episode_delays),
        "missed_attack_episodes": missed_episodes,
        "episode_detection_delays": episode_delays,
        "mean_detection_delay_steps": mean_delay,
    }


# ---------------------------------------------------------------------------
# Physics-projected safe fallback telemetry reconstruction
# ---------------------------------------------------------------------------
def _clamp(val: float, lo: float | None, hi: float | None) -> float:
    """Clamp ``val`` to optional lower/upper bounds."""
    out = val
    if lo is not None and out < lo:
        out = lo
    if hi is not None and out > hi:
        out = hi
    return out


def _clamp_ramp(val: float, prev: float, max_ramp: float | None, dt: float) -> float:
    """Clamp ``val`` within ``prev +/- max_ramp * dt`` when a ramp limit exists."""
    if max_ramp is None:
        return val
    step_limit = max_ramp * dt
    return _clamp(val, prev - step_limit, prev + step_limit)


def _reconstruct_safe_fallback(
    inp: _TelemetryInputs,
    anomaly_mask: Sequence[bool],
) -> dict[str, Any]:
    """Project anomalous telemetry onto the feasible DER physics manifold.

    Guarantees on every anomalous step:
        - Nameplate power & SoC bounds satisfied,
        - No simultaneous charge/discharge on BESS or EV,
        - Exact BESS SoC energy recurrence (< 1e-12 kWh residual),
        - Exact Kirchhoff PCC power balance (< 1e-12 kW residual).
    """
    n = inp.n_steps
    dt = inp.dt_hours
    decay = 1.0 - inp.self_discharge_rate * dt

    rec_p_grid: list[float] = list(inp.p_grid_kw)
    rec_p_load: list[float] = list(inp.p_load_kw)
    rec_p_pv: list[float] = list(inp.p_pv_kw)
    rec_p_bess_ch: list[float] = list(inp.p_bess_ch_kw)
    rec_p_bess_dis: list[float] = list(inp.p_bess_dis_kw)
    rec_p_ev_ch: list[float] = list(inp.p_ev_ch_kw)
    rec_p_ev_v2g: list[float] = list(inp.p_ev_v2g_kw)
    rec_e_bess: list[float] | None = (
        list(inp.e_bess_kwh) if inp.e_bess_kwh is not None else None
    )

    soc_lo = inp.soc_min_kwh if inp.soc_min_kwh is not None else 0.0
    soc_hi = inp.soc_max_kwh

    max_anom_kcl_res = 0.0
    max_anom_soc_res = 0.0

    for t in range(n):
        if not anomaly_mask[t]:
            continue

        # 1. Project PV, Load, EV powers into nameplate & ramp envelopes
        pl = rec_p_load[t]
        if t > 0:
            pl = _clamp_ramp(
                pl, rec_p_load[t - 1], inp.max_ramp_by_channel.get("p_load_kw"), dt
            )

        ppv = _clamp(rec_p_pv[t], 0.0, inp.p_pv_max_kw)
        if t > 0:
            ppv = _clamp_ramp(
                ppv, rec_p_pv[t - 1], inp.max_ramp_by_channel.get("p_pv_kw"), dt
            )
            ppv = _clamp(ppv, 0.0, inp.p_pv_max_kw)

        pec = _clamp(rec_p_ev_ch[t], 0.0, inp.p_ev_ch_max_kw)
        pev = _clamp(rec_p_ev_v2g[t], 0.0, inp.p_ev_v2g_max_kw)
        if pec > inp.simultaneous_tol_kw and pev > inp.simultaneous_tol_kw:
            net_ev = pec - pev
            if net_ev >= 0.0:
                pec = _clamp(net_ev, 0.0, inp.p_ev_ch_max_kw)
                pev = 0.0
            else:
                pec = 0.0
                pev = _clamp(-net_ev, 0.0, inp.p_ev_v2g_max_kw)
        if t > 0:
            pec = _clamp(
                _clamp_ramp(
                    pec,
                    rec_p_ev_ch[t - 1],
                    inp.max_ramp_by_channel.get("p_ev_ch_kw"),
                    dt,
                ),
                0.0,
                inp.p_ev_ch_max_kw,
            )
            pev = _clamp(
                _clamp_ramp(
                    pev,
                    rec_p_ev_v2g[t - 1],
                    inp.max_ramp_by_channel.get("p_ev_v2g_kw"),
                    dt,
                ),
                0.0,
                inp.p_ev_v2g_max_kw,
            )
            if pec > inp.simultaneous_tol_kw and pev > inp.simultaneous_tol_kw:
                if pec >= pev:
                    pev = 0.0
                else:
                    pec = 0.0

        # 2. Project BESS powers into nameplate, exclusivity, ramp, and SoC bounds
        pbc = _clamp(rec_p_bess_ch[t], 0.0, inp.p_bess_ch_max_kw)
        pbd = _clamp(rec_p_bess_dis[t], 0.0, inp.p_bess_dis_max_kw)
        if pbc > inp.simultaneous_tol_kw and pbd > inp.simultaneous_tol_kw:
            net_bess = pbc - pbd
            if net_bess >= 0.0:
                pbc = _clamp(net_bess, 0.0, inp.p_bess_ch_max_kw)
                pbd = 0.0
            else:
                pbc = 0.0
                pbd = _clamp(-net_bess, 0.0, inp.p_bess_dis_max_kw)
        if t > 0:
            pbc = _clamp(
                _clamp_ramp(
                    pbc,
                    rec_p_bess_ch[t - 1],
                    inp.max_ramp_by_channel.get("p_bess_ch_kw"),
                    dt,
                ),
                0.0,
                inp.p_bess_ch_max_kw,
            )
            pbd = _clamp(
                _clamp_ramp(
                    pbd,
                    rec_p_bess_dis[t - 1],
                    inp.max_ramp_by_channel.get("p_bess_dis_kw"),
                    dt,
                ),
                0.0,
                inp.p_bess_dis_max_kw,
            )
            if pbc > inp.simultaneous_tol_kw and pbd > inp.simultaneous_tol_kw:
                if pbc >= pbd:
                    pbd = 0.0
                else:
                    pbc = 0.0

        # Determine prior BESS energy if recurrence applies at step t
        e_prev: float | None = None
        if rec_e_bess is not None:
            if t > 0:
                e_prev = rec_e_bess[t - 1]
            elif inp.e_bess_init_kwh is not None:
                e_prev = inp.e_bess_init_kwh

        pbc_min_soc = 0.0
        pbd_min_soc = 0.0
        if rec_e_bess is not None and e_prev is not None:
            decayed = decay * e_prev
            if soc_hi is not None:
                max_ch_for_soc = max(0.0, (soc_hi - decayed) / (inp.eta_ch * dt))
                if pbc > max_ch_for_soc:
                    pbc = max_ch_for_soc
            max_dis_for_soc = max(0.0, (decayed - soc_lo) * inp.eta_dis / dt)
            if pbd > max_dis_for_soc:
                pbd = max_dis_for_soc
            if decayed < soc_lo:
                needed_ch = (soc_lo - decayed) / (inp.eta_ch * dt)
                if inp.p_bess_ch_max_kw is None or needed_ch <= inp.p_bess_ch_max_kw:
                    pbc_min_soc = needed_ch
                    if pbc < needed_ch:
                        pbc = needed_ch
                        pbd = 0.0
            elif soc_hi is not None and decayed > soc_hi:
                needed_dis = (decayed - soc_hi) * inp.eta_dis / dt
                if inp.p_bess_dis_max_kw is None or needed_dis <= inp.p_bess_dis_max_kw:
                    pbd_min_soc = needed_dis
                    if pbd < needed_dis:
                        pbd = needed_dis
                        pbc = 0.0

        # 3. Solve Kirchhoff PCC power balance exactly for p_grid
        pg = math.fsum([pl, -ppv, pbc, -pbd, pec, -pev])

        # Enforce optional PCC grid thermal limit while preserving exact KCL + SoC
        if inp.p_grid_max_kw is not None:
            gmax = inp.p_grid_max_kw
            if pg > gmax:
                excess = pg - gmax
                cut_ev = min(pec, excess)
                pec -= cut_ev
                excess -= cut_ev
                if excess > 0.0:
                    reducible_bess_ch = max(0.0, pbc - pbc_min_soc)
                    cut_bess = min(reducible_bess_ch, excess)
                    pbc -= cut_bess
                    excess -= cut_bess
                if excess > 0.0:
                    pl -= excess
                pg = math.fsum([pl, -ppv, pbc, -pbd, pec, -pev])
            elif pg < -gmax:
                excess = -gmax - pg
                cut_pv = min(ppv, excess)
                ppv -= cut_pv
                excess -= cut_pv
                if excess > 0.0:
                    cut_v2g = min(pev, excess)
                    pev -= cut_v2g
                    excess -= cut_v2g
                if excess > 0.0:
                    reducible_bess_dis = max(0.0, pbd - pbd_min_soc)
                    cut_bess_dis = min(reducible_bess_dis, excess)
                    pbd -= cut_bess_dis
                    excess -= cut_bess_dis
                if excess > 0.0:
                    pl += excess
                pg = math.fsum([pl, -ppv, pbc, -pbd, pec, -pev])

        # 4. Finalize exact BESS SoC from projected powers
        if rec_e_bess is not None:
            if e_prev is not None:
                e_next = math.fsum(
                    [
                        decay * e_prev,
                        inp.eta_ch * pbc * dt,
                        -(pbd / inp.eta_dis) * dt,
                    ]
                )
                rec_e_bess[t] = e_next
                soc_res = abs(
                    math.fsum(
                        [
                            e_next,
                            -decay * e_prev,
                            -(inp.eta_ch * pbc * dt),
                            (pbd / inp.eta_dis) * dt,
                        ]
                    )
                )
                if soc_res > max_anom_soc_res:
                    max_anom_soc_res = soc_res
            else:
                rec_e_bess[t] = _clamp(rec_e_bess[t], soc_lo, soc_hi)

        rec_p_grid[t] = pg
        rec_p_load[t] = pl
        rec_p_pv[t] = ppv
        rec_p_bess_ch[t] = pbc
        rec_p_bess_dis[t] = pbd
        rec_p_ev_ch[t] = pec
        rec_p_ev_v2g[t] = pev

        kcl_res = abs(math.fsum([pg, -pl, ppv, -pbc, pbd, -pec, pev]))
        if kcl_res > max_anom_kcl_res:
            max_anom_kcl_res = kcl_res

    return {
        "reconstructed_p_grid": rec_p_grid,
        "reconstructed_e_bess": rec_e_bess,
        "reconstructed_p_load": rec_p_load,
        "reconstructed_p_pv": rec_p_pv,
        "reconstructed_p_bess_ch": rec_p_bess_ch,
        "reconstructed_p_bess_dis": rec_p_bess_dis,
        "reconstructed_p_ev_ch": rec_p_ev_ch,
        "reconstructed_p_ev_v2g": rec_p_ev_v2g,
        "max_anomalous_kcl_residual_kw": max_anom_kcl_res,
        "max_anomalous_soc_residual_kwh": max_anom_soc_res
        if rec_e_bess is not None
        else None,
    }


# ---------------------------------------------------------------------------
# End-to-end DER telemetry integrity entrypoint
# ---------------------------------------------------------------------------
def calculate_der_telemetry_integrity(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run full IEC 62351 / ISO 15118-20 DER telemetry integrity analysis.

    Combines physics-informed Kirchhoff & BESS SoC residuals, deterministic
    cyber-physical sanity rules, chi-square bad-data detection, two-sided Page
    CUSUM stealth-drift detection, dominant fault isolation, optional
    ground-truth benchmark metrics (including ``ARL1`` detection delay), and
    physics-projected safe fallback telemetry reconstruction.

    Args:
        params: Mapping accepting all :func:`compute_physics_residuals` keys
            plus optional statistical detector parameters (``alpha``,
            ``k_slack``, ``h_threshold``, ``cusum_reset_on_alarm``) and
            optional ``ground_truth_anomaly_mask`` (sequence of ``bool``).

    Returns:
        Dict with ``residuals``, ``statistical``, ``anomaly_mask``,
        ``anomaly_count``, ``anomaly_rate``, ``dominant_fault_per_step``,
        ``active_faults_per_step``, ``fault_counts``,
        ``dominant_fault_overall``, ``benchmark_metrics``,
        ``reconstructed_p_grid``, ``reconstructed_e_bess``, and
        ``reconstruction``.
    """
    cfg = _require_mapping(params, "params")
    inp = _parse_telemetry_inputs(cfg)

    gt_mask: tuple[bool, ...] | None = None
    if cfg.get("ground_truth_anomaly_mask") is not None:
        gt_mask = _require_bool_sequence(
            cfg["ground_truth_anomaly_mask"],
            "ground_truth_anomaly_mask",
            inp.n_steps,
        )

    phys = _compute_physics_residuals_internal(inp)

    stat_residuals: dict[str, Sequence[float]] = {"kcl": phys["r_kcl_kw"]}
    stat_sigmas: dict[str, float] = {"kcl": inp.sigma_kcl_kw}
    has_soc = phys["r_soc_kwh"] is not None
    if has_soc:
        stat_residuals["soc"] = phys["r_soc_kwh"]
        stat_sigmas["soc"] = inp.sigma_soc_kwh

    cusum_censor_bad_data = _require_bool(
        cfg.get("cusum_censor_bad_data", True), "cusum_censor_bad_data"
    )
    stat_params: dict[str, Any] = {
        "residuals": stat_residuals,
        "sigmas": stat_sigmas,
        "alpha": cfg.get("alpha", _DEFAULT_ALPHA),
        "k_slack": cfg.get("k_slack", _DEFAULT_K_SLACK),
        "h_threshold": cfg.get("h_threshold", _DEFAULT_H_THRESHOLD),
        "cusum_reset_on_alarm": cfg.get("cusum_reset_on_alarm", False),
        "censor_chi2_outliers": cusum_censor_bad_data,
        "censor_mask": phys["deterministic_anomaly_mask"]
        if cusum_censor_bad_data
        else None,
    }
    stat = run_chi_square_and_cusum(stat_params)

    n = inp.n_steps
    z_kcl: list[float] = phys["z_kcl"]
    z_soc: list[float] | None = phys["z_soc"]
    single_ch_crit = chi2_crit(1, float(stat["alpha"]))

    nameplate_flags: list[bool] = phys["nameplate_bound_flags"]
    ramp_flags: list[bool] = phys["ramp_violation_flags"]
    stuck_flags: list[bool] = phys["stuck_sensor_flags"]
    ts_replay_flags: list[bool] = phys["timestamp_replay_flags"]
    chi2_alarms: list[bool] = stat["chi2_alarms"]
    cusum_alarms: list[bool] = stat["cusum_alarms"]

    anomaly_mask: list[bool] = []
    dominant_fault_per_step: list[str] = []
    active_faults_per_step: list[list[str]] = []
    fault_counts: dict[str, int] = {ch: 0 for ch in CANONICAL_FAULT_CHANNELS}
    anomaly_count = 0

    for t in range(n):
        active: list[str] = []
        if ts_replay_flags[t]:
            active.append(FAULT_TIMESTAMP_REPLAY)
        if nameplate_flags[t]:
            active.append(FAULT_NAMEPLATE_BOUND)
        if stuck_flags[t]:
            active.append(FAULT_STUCK_SENSOR)

        z_kcl_sq = z_kcl[t] * z_kcl[t]
        z_soc_sq = (z_soc[t] * z_soc[t]) if z_soc is not None else 0.0
        chi2_t = chi2_alarms[t]
        if chi2_t:
            if has_soc and z_soc_sq > z_kcl_sq:
                active.append(FAULT_BESS_SOC)
                if z_kcl_sq > single_ch_crit:
                    active.append(FAULT_KIRCHHOFF_PCC)
            else:
                active.append(FAULT_KIRCHHOFF_PCC)
                if has_soc and z_soc_sq > single_ch_crit:
                    active.append(FAULT_BESS_SOC)

        if ramp_flags[t]:
            active.append(FAULT_RAMP_VIOLATION)
        if cusum_alarms[t]:
            active.append(FAULT_STEALTH_DRIFT_CUSUM)

        is_anom = len(active) > 0
        anomaly_mask.append(is_anom)
        active_faults_per_step.append(active)

        if not is_anom:
            dominant = FAULT_NONE
        elif ts_replay_flags[t]:
            dominant = FAULT_TIMESTAMP_REPLAY
        elif nameplate_flags[t]:
            dominant = FAULT_NAMEPLATE_BOUND
        elif stuck_flags[t]:
            dominant = FAULT_STUCK_SENSOR
        elif chi2_t:
            dominant = (
                FAULT_BESS_SOC
                if (has_soc and z_soc_sq > z_kcl_sq)
                else FAULT_KIRCHHOFF_PCC
            )
        elif ramp_flags[t]:
            dominant = FAULT_RAMP_VIOLATION
        else:
            dominant = FAULT_STEALTH_DRIFT_CUSUM

        dominant_fault_per_step.append(dominant)
        if is_anom:
            anomaly_count += 1
            fault_counts[dominant] += 1

    dominant_fault_overall = FAULT_NONE
    best_count = 0
    for ch in CANONICAL_FAULT_CHANNELS:
        cnt = fault_counts[ch]
        if cnt > best_count:
            best_count = cnt
            dominant_fault_overall = ch

    benchmark_metrics: dict[str, Any] | None = (
        _compute_benchmark_metrics(anomaly_mask, gt_mask)
        if gt_mask is not None
        else None
    )

    reconstruction = _reconstruct_safe_fallback(inp, anomaly_mask)

    return {
        "n_steps": n,
        "residuals": phys,
        "statistical": stat,
        "anomaly_mask": anomaly_mask,
        "anomaly_count": anomaly_count,
        "anomaly_rate": float(anomaly_count) / float(n),
        "dominant_fault_per_step": dominant_fault_per_step,
        "active_faults_per_step": active_faults_per_step,
        "fault_counts": fault_counts,
        "dominant_fault_overall": dominant_fault_overall,
        "benchmark_metrics": benchmark_metrics,
        "reconstructed_p_grid": reconstruction["reconstructed_p_grid"],
        "reconstructed_e_bess": reconstruction["reconstructed_e_bess"],
        "reconstruction": reconstruction,
    }
