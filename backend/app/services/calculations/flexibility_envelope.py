"""KER4 / T3.3 conservative & stochastic flexibility regions and disaggregation engine.

Pure calculation module (stdlib-only: ``__future__``, ``math``, ``typing``;
zero DB, ORM, FastAPI, numpy, or third-party imports). All public calculation
entrypoints follow a strict ``dict[str, Any]`` in / ``dict[str, Any]`` out
contract with deterministic execution and magnitude-scaled floating-point
tolerances.

Sign convention (``"load_positive"`` — applied consistently across all DERs):
- ``p_kw > 0``: grid import / charging / electrical consumption.
- ``p_kw < 0``: grid export / discharging / electrical generation.
- Cumulative electrical energy at step ``t``:
  ``E[t] = sum_{k=0}^{t} p[k] * dt_hours``.

Supported DER models:
- ``BESS``: Stationary battery storage with asymmetric charge/discharge power
  limits, round-trip efficiencies ``eta_charge``, ``eta_discharge`` in ``(0, 1]``,
  SoC bounds, optional terminal SoC window, and optional ramp limits.
- ``EV_V2G``: Electric vehicle charger (unidirectional or bidirectional V2G)
  with per-step availability mask or arrival/departure window and backward-
  tightened departure SoC target.
- ``HEAT_PUMP_TCL``: First-order RC thermostatically controlled load
  (exact ZOH discretization) mapped into electrical power and cumulative
  energy envelopes preserving zone temperature inside ``[t_min_c, t_max_c]``.
- ``CURTAILABLE_PV``: Solar PV array with per-step available generation
  ``available_pv_kw[t] >= 0``, operating in ``[-available_pv_kw[t], 0.0]``.
"""

from __future__ import annotations

import math
from typing import Any

SIGN_CONVENTION = "load_positive"
SUPPORTED_ASSET_TYPES = frozenset({"BESS", "EV_V2G", "HEAT_PUMP_TCL", "CURTAILABLE_PV"})

# Acklam rational approximation coefficients for inverse standard normal CDF.
_PROBIT_A = (
    -3.969683028665376e01,
    2.209460984245205e02,
    -2.759285104469687e02,
    1.383577518672690e02,
    -3.066479806614716e01,
    2.506628277459239e00,
)
_PROBIT_B = (
    -5.447609879822406e01,
    1.615858368580409e02,
    -1.556989798598866e02,
    6.680131188771972e01,
    -1.328068155288572e01,
)
_PROBIT_C = (
    -7.784894002430293e-03,
    -3.223964580411365e-01,
    -2.400758277161838e00,
    -2.549732539343734e00,
    4.374664141464968e00,
    2.938163982698783e00,
)
_PROBIT_D = (
    7.784695709041462e-03,
    3.224671290700398e-01,
    2.445134137142996e00,
    3.754408661907416e00,
)
_PROBIT_P_LOW = 0.02425
_PROBIT_P_HIGH = 1.0 - _PROBIT_P_LOW
_INV_SQRT_2 = 1.0 / math.sqrt(2.0)
_INV_SQRT_2PI = 1.0 / math.sqrt(2.0 * math.pi)


# ---------------------------------------------------------------------------
# Numerical & validation helpers
# ---------------------------------------------------------------------------


def _tol(scale: float = 1.0) -> float:
    """Return magnitude-scaled absolute tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _is_close(a: float, b: float, scale: float = 1.0) -> bool:
    """Compare two floats with magnitude-scaled ``math.isclose``."""
    eff_scale = max(abs(scale), abs(a), abs(b))
    return math.isclose(
        a,
        b,
        rel_tol=1e-9,
        abs_tol=max(1e-12, 1e-9 * eff_scale),
    )


def _prefix_sum(values: list[float], scale: float = 1.0) -> list[float]:
    """Compute compensated running prefix sum (Neumaier) in O(N) time."""
    out: list[float] = []
    running = 0.0
    comp = 0.0
    for val in values:
        item = val * scale
        temp = running + item
        if abs(running) >= abs(item):
            comp += (running - temp) + item
        else:
            comp += (item - temp) + running
        running = temp
        out.append(running + comp)
    return out


def _validate_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    """Validate a finite numeric scalar, rejecting booleans, NaN, and Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {val}")
    if min_val is not None:
        if strict_min and val <= min_val:
            raise ValueError(f"{name} must be > {min_val}, got {val}")
        if not strict_min and val < min_val:
            raise ValueError(f"{name} must be >= {min_val}, got {val}")
    if max_val is not None:
        if strict_max and val >= max_val:
            raise ValueError(f"{name} must be < {max_val}, got {val}")
        if not strict_max and val > max_val:
            raise ValueError(f"{name} must be <= {max_val}, got {val}")
    return val


def _validate_optional_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float | None:
    """Validate an optional finite numeric scalar."""
    if value is None:
        return None
    return _validate_float(
        value,
        name,
        min_val=min_val,
        max_val=max_val,
        strict_min=strict_min,
        strict_max=strict_max,
    )


def _validate_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Validate an integer scalar, strictly rejecting booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_val is not None and value < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {value}")
    if max_val is not None and value > max_val:
        raise ValueError(f"{name} must be <= {max_val}, got {value}")
    return value


def _validate_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_val: float | None = None,
    max_val: float | None = None,
) -> list[float]:
    """Validate a non-empty list/tuple of finite floats."""
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of numbers")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length {len(value)} does not match horizon {expected_len}"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_float(
                item,
                f"{name}[{idx}]",
                min_val=min_val,
                max_val=max_val,
            )
        )
    return out


def _validate_bool_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
) -> list[bool]:
    """Validate a non-empty list/tuple of strict booleans."""
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of booleans")
    if len(value) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length {len(value)} does not match horizon {expected_len}"
        )
    out: list[bool] = []
    for idx, item in enumerate(value):
        if not isinstance(item, bool):
            raise ValueError(f"{name}[{idx}] must be a bool, got {type(item).__name__}")
        out.append(item)
    return out


def _validate_sigma_series(
    value: Any,
    name: str,
    horizon: int,
) -> list[float]:
    """Validate per-step or scalar non-negative forecast std-dev series."""
    if value is None:
        return [0.0] * horizon
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _validate_float(value, name, min_val=0.0)
        return [scalar] * horizon
    return _validate_float_series(value, name, expected_len=horizon, min_val=0.0)


def _clamp(value: float, lower: float, upper: float) -> float:
    if value < lower:
        return lower
    if value > upper:
        return upper
    return value


def _snap_interval(
    lo: float, hi: float, scale: float, err_msg: str
) -> tuple[float, float]:
    """Verify ``lo <= hi`` within scaled tolerance, snapping tiny inversions to midpoint."""
    if lo > hi + _tol(scale):
        raise ValueError(err_msg)
    if lo > hi:
        mid = 0.5 * (lo + hi)
        return mid, mid
    return lo, hi


def _tighten_power_bounds_for_ramps(
    p_min: list[float],
    p_max: list[float],
    ramp_up: float | None,
    ramp_down: float | None,
    p_initial: float | None,
) -> tuple[list[float], list[float]]:
    """Apply forward-backward ramp tightening to per-step power bounds."""
    n = len(p_min)
    lo = list(p_min)
    hi = list(p_max)
    if ramp_up is None and ramp_down is None:
        return lo, hi

    if p_initial is not None:
        if ramp_down is not None:
            lo[0] = max(lo[0], p_initial - ramp_down)
        if ramp_up is not None:
            hi[0] = min(hi[0], p_initial + ramp_up)

    for t in range(1, n):
        if ramp_down is not None:
            lo[t] = max(lo[t], lo[t - 1] - ramp_down)
        if ramp_up is not None:
            hi[t] = min(hi[t], hi[t - 1] + ramp_up)

    for t in range(n - 2, -1, -1):
        if ramp_up is not None:
            lo[t] = max(lo[t], lo[t + 1] - ramp_up)
        if ramp_down is not None:
            hi[t] = min(hi[t], hi[t + 1] + ramp_down)

    for t in range(n):
        scale = max(1.0, abs(lo[t]), abs(hi[t]))
        lo[t], hi[t] = _snap_interval(
            lo[t],
            hi[t],
            scale,
            f"Infeasible power/ramp bounds at step {t}: p_min={lo[t]} > p_max={hi[t]}",
        )
    return lo, hi


# ---------------------------------------------------------------------------
# Acklam inverse normal CDF (probit)
# ---------------------------------------------------------------------------


def probit(p: float) -> float:
    """Compute the inverse standard normal CDF ``Phi^{-1}(p)`` for ``p in (0, 1)``.

    Uses Peter J. Acklam's rational approximation (< 1.15e-9 error) followed by
    one Halley-safe Newton refinement step with ``math.erfc`` in the lower half
    (and exact odd symmetry for ``p > 0.5``) to eliminate upper-tail cancellation.
    """
    prob = _validate_float(
        p, "p", min_val=0.0, max_val=1.0, strict_min=True, strict_max=True
    )
    if prob == 0.5:
        return 0.0
    if prob > 0.5:
        return -probit(1.0 - prob)

    if prob < _PROBIT_P_LOW:
        q = math.sqrt(-2.0 * math.log(prob))
        num = (
            (((_PROBIT_C[0] * q + _PROBIT_C[1]) * q + _PROBIT_C[2]) * q + _PROBIT_C[3])
            * q
            + _PROBIT_C[4]
        ) * q + _PROBIT_C[5]
        den = (
            ((_PROBIT_D[0] * q + _PROBIT_D[1]) * q + _PROBIT_D[2]) * q + _PROBIT_D[3]
        ) * q + 1.0
        x = num / den
    else:
        q = prob - 0.5
        r = q * q
        num = (
            (
                (
                    ((_PROBIT_A[0] * r + _PROBIT_A[1]) * r + _PROBIT_A[2]) * r
                    + _PROBIT_A[3]
                )
                * r
                + _PROBIT_A[4]
            )
            * r
            + _PROBIT_A[5]
        ) * q
        den = (
            (((_PROBIT_B[0] * r + _PROBIT_B[1]) * r + _PROBIT_B[2]) * r + _PROBIT_B[3])
            * r
            + _PROBIT_B[4]
        ) * r + 1.0
        x = num / den

    # Single Newton refinement step using exact stdlib erfc in lower tail (x < 0).
    cdf_x = 0.5 * math.erfc(-x * _INV_SQRT_2)
    pdf_x = _INV_SQRT_2PI * math.exp(-0.5 * x * x)
    if pdf_x > 0.0:
        x -= (cdf_x - prob) / pdf_x
    return x


# ---------------------------------------------------------------------------
# Storage (BESS / EV_V2G) exact physics helpers
# ---------------------------------------------------------------------------


def _storage_delta_soc(
    power_kw: float,
    dt_hours: float,
    eta_charge: float,
    eta_discharge: float,
) -> float:
    """Exact internal SoC increment (kWh) for electrical power ``power_kw``."""
    if power_kw >= 0.0:
        return eta_charge * power_kw * dt_hours
    return (power_kw * dt_hours) / eta_discharge


def _storage_inv_delta_soc(
    delta_soc_kwh: float,
    dt_hours: float,
    eta_charge: float,
    eta_discharge: float,
) -> float:
    """Inverse of ``_storage_delta_soc`` returning electrical power (kW)."""
    if delta_soc_kwh >= 0.0:
        return delta_soc_kwh / (eta_charge * dt_hours)
    return (delta_soc_kwh * eta_discharge) / dt_hours


def _storage_loss_kwh(
    power_kw: float,
    dt_hours: float,
    eta_charge: float,
    eta_discharge: float,
) -> float:
    """Non-negative round-trip conversion loss ``p*dt - delta_soc(p)`` (kWh)."""
    if power_kw >= 0.0:
        return (1.0 - eta_charge) * power_kw * dt_hours
    return ((1.0 / eta_discharge) - 1.0) * (-power_kw) * dt_hours


def _storage_energy_from_soc_delta(
    delta_soc_kwh: float,
    eta_charge: float,
    eta_discharge: float,
) -> float:
    """Monotonic electrical energy (kWh) corresponding to ``delta_soc_kwh``."""
    if delta_soc_kwh >= 0.0:
        return delta_soc_kwh / eta_charge
    return delta_soc_kwh * eta_discharge


def _storage_ramp_continuation_bounds(
    *,
    t: int,
    soc_cur: float,
    lo_init: float,
    hi_init: float,
    p_min: list[float],
    p_max: list[float],
    state_min: list[float],
    state_max: list[float],
    soc_min: float,
    soc_max: float,
    dt_hours: float,
    eta_charge: float,
    eta_discharge: float,
    ramp_up: float | None,
    ramp_down: float | None,
) -> tuple[float, float]:
    """Tighten 1-step storage power interval so a ramp-feasible continuation exists to horizon."""
    if ramp_up is None and ramp_down is None:
        return lo_init, hi_init

    n = len(p_min)
    s_eps = 1e-13 * max(1.0, abs(soc_max), abs(soc_min))

    def _lower_ok(p_t: float) -> bool:
        s = soc_cur + _storage_delta_soc(p_t, dt_hours, eta_charge, eta_discharge)
        if s < state_min[t + 1] - s_eps:
            return False
        if ramp_up is None:
            return True
        s = min(soc_max, s)
        p_prev = p_t
        for k in range(t + 1, n):
            p_k = _clamp(p_prev + ramp_up, p_min[k], p_max[k])
            s = min(
                soc_max,
                s + _storage_delta_soc(p_k, dt_hours, eta_charge, eta_discharge),
            )
            if s < state_min[k + 1] - s_eps:
                return False
            if p_k >= p_max[k] - 1e-12:
                return True
            p_prev = p_k
        return True

    def _upper_ok(p_t: float) -> bool:
        s = soc_cur + _storage_delta_soc(p_t, dt_hours, eta_charge, eta_discharge)
        if s > state_max[t + 1] + s_eps:
            return False
        if ramp_down is None:
            return True
        s = max(soc_min, s)
        p_prev = p_t
        for k in range(t + 1, n):
            p_k = _clamp(p_prev - ramp_down, p_min[k], p_max[k])
            s = max(
                soc_min,
                s + _storage_delta_soc(p_k, dt_hours, eta_charge, eta_discharge),
            )
            if s > state_max[k + 1] + s_eps:
                return False
            if p_k <= p_min[k] + 1e-12:
                return True
            p_prev = p_k
        return True

    lo = lo_init
    hi = hi_init
    if not _lower_ok(lo):
        if not _lower_ok(hi):
            return hi, hi
        a_b, b_b = lo, hi
        for _ in range(32):
            mid = 0.5 * (a_b + b_b)
            if _lower_ok(mid):
                b_b = mid
            else:
                a_b = mid
        lo = b_b

    if not _upper_ok(hi):
        if not _upper_ok(lo):
            return lo, lo
        a_b, b_b = lo, hi
        for _ in range(32):
            mid = 0.5 * (a_b + b_b)
            if _upper_ok(mid):
                a_b = mid
            else:
                b_b = mid
        hi = a_b

    return (lo, hi) if lo <= hi else (0.5 * (lo + hi), 0.5 * (lo + hi))


def _thermal_ramp_continuation_bounds(
    *,
    t: int,
    t_cur: float,
    lo_init: float,
    hi_init: float,
    p_min: list[float],
    p_max: list[float],
    state_min: list[float],
    state_max: list[float],
    t_min_c: float,
    t_max_c: float,
    a_decay: float,
    b_gain: float,
    outdoor_temp_c: list[float],
    ramp_up: float | None,
    ramp_down: float | None,
) -> tuple[float, float]:
    """Tighten 1-step heat-pump power interval so a ramp-feasible thermal continuation exists."""
    if ramp_up is None and ramp_down is None:
        return lo_init, hi_init

    n = len(p_min)
    t_eps = 1e-13 * max(1.0, abs(t_max_c), abs(t_min_c))

    def _lower_ok(p_t: float) -> bool:
        temp = a_decay * t_cur + (1.0 - a_decay) * outdoor_temp_c[t] + b_gain * p_t
        if temp < state_min[t + 1] - t_eps:
            return False
        if ramp_up is None:
            return True
        temp = min(t_max_c, temp)
        p_prev = p_t
        for k in range(t + 1, n):
            p_k = _clamp(p_prev + ramp_up, p_min[k], p_max[k])
            temp = min(
                t_max_c,
                a_decay * temp + (1.0 - a_decay) * outdoor_temp_c[k] + b_gain * p_k,
            )
            if temp < state_min[k + 1] - t_eps:
                return False
            if p_k >= p_max[k] - 1e-12:
                return True
            p_prev = p_k
        return True

    def _upper_ok(p_t: float) -> bool:
        temp = a_decay * t_cur + (1.0 - a_decay) * outdoor_temp_c[t] + b_gain * p_t
        if temp > state_max[t + 1] + t_eps:
            return False
        if ramp_down is None:
            return True
        temp = max(t_min_c, temp)
        p_prev = p_t
        for k in range(t + 1, n):
            p_k = _clamp(p_prev - ramp_down, p_min[k], p_max[k])
            temp = max(
                t_min_c,
                a_decay * temp + (1.0 - a_decay) * outdoor_temp_c[k] + b_gain * p_k,
            )
            if temp > state_max[k + 1] + t_eps:
                return False
            if p_k <= p_min[k] + 1e-12:
                return True
            p_prev = p_k
        return True

    lo = lo_init
    hi = hi_init
    if not _lower_ok(lo):
        if not _lower_ok(hi):
            return hi, hi
        a_b, b_b = lo, hi
        for _ in range(32):
            mid = 0.5 * (a_b + b_b)
            if _lower_ok(mid):
                b_b = mid
            else:
                a_b = mid
        lo = b_b

    if not _upper_ok(hi):
        if not _upper_ok(lo):
            return lo, lo
        a_b, b_b = lo, hi
        for _ in range(32):
            mid = 0.5 * (a_b + b_b)
            if _upper_ok(mid):
                a_b = mid
            else:
                b_b = mid
        hi = a_b

    return (lo, hi) if lo <= hi else (0.5 * (lo + hi), 0.5 * (lo + hi))


def _build_storage_center(
    *,
    asset_id: str,
    horizon: int,
    dt_hours: float,
    p_min: list[float],
    p_max: list[float],
    feas_min: list[float],
    feas_max: list[float],
    soc_min_kwh: float,
    soc_max_kwh: float,
    soc_initial_kwh: float,
    soc_final_min_kwh: float,
    soc_final_max_kwh: float,
    eta_charge: float,
    eta_discharge: float,
    ramp_up: float | None,
    ramp_down: float | None,
    p_initial: float | None,
) -> list[float]:
    """Construct a guaranteed-feasible interior center trajectory for storage (BESS / EV_V2G)."""
    soc_scale = max(1.0, abs(soc_max_kwh), abs(soc_min_kwh))

    # Fast O(N) path when no ramp limits constrain the trajectory.
    if ramp_up is None and ramp_down is None:
        p_center: list[float] = []
        soc_cur = soc_initial_kwh
        for t in range(horizon):
            p_need_min = _storage_inv_delta_soc(
                feas_min[t + 1] - soc_cur, dt_hours, eta_charge, eta_discharge
            )
            p_need_max = _storage_inv_delta_soc(
                feas_max[t + 1] - soc_cur, dt_hours, eta_charge, eta_discharge
            )
            lo_t, hi_t = _snap_interval(
                max(p_min[t], p_need_min),
                min(p_max[t], p_need_max),
                max(1.0, abs(p_min[t]), abs(p_max[t])),
                f"{asset_id}: infeasible SoC trajectory at step {t}",
            )
            s_target = 0.5 * (feas_min[t + 1] + feas_max[t + 1])
            p_target = _storage_inv_delta_soc(
                s_target - soc_cur, dt_hours, eta_charge, eta_discharge
            )
            p_chosen = _clamp(p_target, lo_t, hi_t)
            p_center.append(p_chosen)
            soc_cur += _storage_delta_soc(p_chosen, dt_hours, eta_charge, eta_discharge)
        return p_center

    # Ramp-aware parametric simulation: monotone in power bias u, respecting [soc_min, soc_max] braking.
    box_s_min = [soc_min_kwh] * (horizon + 1)
    box_s_max = [soc_max_kwh] * (horizon + 1)

    def _simulate_bias(bias: float) -> tuple[bool, list[float], float]:
        traj: list[float] = []
        soc = soc_initial_kwh
        prev = p_initial
        for t in range(horizon):
            lo_t = p_min[t]
            hi_t = p_max[t]
            if prev is not None:
                if ramp_down is not None:
                    lo_t = max(lo_t, prev - ramp_down)
                if ramp_up is not None:
                    hi_t = min(hi_t, prev + ramp_up)
            p_need_min = _storage_inv_delta_soc(
                soc_min_kwh - soc, dt_hours, eta_charge, eta_discharge
            )
            p_need_max = _storage_inv_delta_soc(
                soc_max_kwh - soc, dt_hours, eta_charge, eta_discharge
            )
            lo_t = max(lo_t, p_need_min)
            hi_t = min(hi_t, p_need_max)
            p_scale = max(1.0, abs(p_min[t]), abs(p_max[t]))
            if lo_t > hi_t + _tol(p_scale):
                return False, traj, soc
            if lo_t > hi_t:
                mid = 0.5 * (lo_t + hi_t)
                lo_t, hi_t = mid, mid
            lo_t, hi_t = _storage_ramp_continuation_bounds(
                t=t,
                soc_cur=soc,
                lo_init=lo_t,
                hi_init=hi_t,
                p_min=p_min,
                p_max=p_max,
                state_min=box_s_min,
                state_max=box_s_max,
                soc_min=soc_min_kwh,
                soc_max=soc_max_kwh,
                dt_hours=dt_hours,
                eta_charge=eta_charge,
                eta_discharge=eta_discharge,
                ramp_up=ramp_up,
                ramp_down=ramp_down,
            )
            p_chosen = _clamp(bias, lo_t, hi_t)
            soc_next = soc + _storage_delta_soc(
                p_chosen, dt_hours, eta_charge, eta_discharge
            )
            if soc_next < soc_min_kwh - _tol(
                soc_scale
            ) or soc_next > soc_max_kwh + _tol(soc_scale):
                return False, traj, soc_next
            traj.append(p_chosen)
            soc = soc_next
            prev = p_chosen
        return True, traj, soc

    u_lo = min(p_min)
    u_hi = max(p_max)
    ok_lo, traj_lo, s_lo = _simulate_bias(u_lo)
    ok_hi, traj_hi, s_hi = _simulate_bias(u_hi)
    if not ok_lo or not ok_hi:
        raise ValueError(
            f"{asset_id}: ramp limits make feasible SoC trajectory unreachable"
        )

    ach_min = max(s_lo, soc_final_min_kwh)
    ach_max = min(s_hi, soc_final_max_kwh)
    if ach_min > ach_max + _tol(soc_scale):
        raise ValueError(
            f"{asset_id}: ramp limits make terminal SoC target "
            f"[{soc_final_min_kwh}, {soc_final_max_kwh}] unreachable "
            f"(ramp-reachable=[{s_lo:.6f}, {s_hi:.6f}])"
        )
    s_target = 0.5 * (ach_min + ach_max)
    if _is_close(s_lo, s_target, scale=soc_scale):
        return traj_lo
    if _is_close(s_hi, s_target, scale=soc_scale):
        return traj_hi

    a_u = u_lo
    b_u = u_hi
    best_traj = traj_hi
    best_err = abs(s_hi - s_target)
    if abs(s_lo - s_target) < best_err:
        best_traj = traj_lo
        best_err = abs(s_lo - s_target)

    for _ in range(48):
        mid_u = 0.5 * (a_u + b_u)
        ok_m, traj_m, s_m = _simulate_bias(mid_u)
        if not ok_m:
            a_u = mid_u
            continue
        err_m = abs(s_m - s_target)
        if err_m < best_err:
            best_traj = traj_m
            best_err = err_m
        if err_m <= _tol(soc_scale) * 0.1:
            break
        if s_m < s_target:
            a_u = mid_u
        else:
            b_u = mid_u

    return best_traj


def _build_storage_envelope(
    *,
    asset_id: str,
    asset_type: str,
    horizon: int,
    dt_hours: float,
    p_min_raw: list[float],
    p_max_raw: list[float],
    soc_min_kwh: float,
    soc_max_kwh: float,
    soc_initial_kwh: float,
    soc_final_min_kwh: float,
    soc_final_max_kwh: float,
    eta_charge: float,
    eta_discharge: float,
    ramp_up: float | None,
    ramp_down: float | None,
    p_initial: float | None,
    p_baseline_input: list[float] | None,
    sigma_kw: list[float],
    connected: list[bool] | None = None,
) -> dict[str, Any]:
    """Construct exact outer + guaranteed-feasible inner envelope for BESS or EV_V2G."""
    p_min, p_max = _tighten_power_bounds_for_ramps(
        p_min_raw, p_max_raw, ramp_up, ramp_down, p_initial
    )

    # Forward reachable SoC tunnel [0..horizon].
    soc_scale = max(1.0, abs(soc_max_kwh), abs(soc_min_kwh))
    fwd_min: list[float] = [soc_initial_kwh] * (horizon + 1)
    fwd_max: list[float] = [soc_initial_kwh] * (horizon + 1)
    for t in range(horizon):
        ds_min = _storage_delta_soc(p_min[t], dt_hours, eta_charge, eta_discharge)
        ds_max = _storage_delta_soc(p_max[t], dt_hours, eta_charge, eta_discharge)
        fwd_min[t + 1], fwd_max[t + 1] = _snap_interval(
            max(soc_min_kwh, fwd_min[t] + ds_min),
            min(soc_max_kwh, fwd_max[t] + ds_max),
            soc_scale,
            f"{asset_id}: infeasible SoC bounds at step {t}",
        )

    # Backward reachable SoC tunnel tightened from terminal target.
    feas_min = list(fwd_min)
    feas_max = list(fwd_max)
    feas_min[horizon], feas_max[horizon] = _snap_interval(
        max(feas_min[horizon], soc_final_min_kwh),
        min(feas_max[horizon], soc_final_max_kwh),
        soc_scale,
        f"{asset_id}: terminal SoC target [{soc_final_min_kwh}, {soc_final_max_kwh}] "
        f"is unreachable (reachable=[{fwd_min[horizon]:.6f}, {fwd_max[horizon]:.6f}])",
    )

    for t in range(horizon - 1, -1, -1):
        ds_min = _storage_delta_soc(p_min[t], dt_hours, eta_charge, eta_discharge)
        ds_max = _storage_delta_soc(p_max[t], dt_hours, eta_charge, eta_discharge)
        feas_min[t], feas_max[t] = _snap_interval(
            max(feas_min[t], feas_min[t + 1] - ds_max),
            min(feas_max[t], feas_max[t + 1] - ds_min),
            soc_scale,
            f"{asset_id}: infeasible backward SoC corridor at step {t}",
        )

    # Tighten per-step power bounds with 1-step state reachability, then re-enforce ramp closure.
    for t in range(horizon):
        p_lo_step = _storage_inv_delta_soc(
            feas_min[t + 1] - feas_max[t], dt_hours, eta_charge, eta_discharge
        )
        p_hi_step = _storage_inv_delta_soc(
            feas_max[t + 1] - feas_min[t], dt_hours, eta_charge, eta_discharge
        )
        lo_p = max(p_min[t], p_lo_step)
        hi_p = min(p_max[t], p_hi_step)
        p_min[t], p_max[t] = (
            (lo_p, hi_p) if lo_p <= hi_p else (0.5 * (lo_p + hi_p), 0.5 * (lo_p + hi_p))
        )
    p_min, p_max = _tighten_power_bounds_for_ramps(
        p_min, p_max, ramp_up, ramp_down, p_initial
    )

    is_lossless = _is_close(eta_charge, 1.0) and _is_close(eta_discharge, 1.0)
    is_pure_charge = all(val >= -1e-12 for val in p_min)
    is_pure_discharge = all(val <= 1e-12 for val in p_max)
    is_exact_linear = is_lossless or is_pure_charge or is_pure_discharge

    # Outer cumulative electrical energy bounds (valid for ALL physically feasible trajectories,
    # including lossy cycling / discharge-then-charge under ramp constraints).
    cum_p_min = _prefix_sum(p_min, dt_hours)
    cum_p_max = _prefix_sum(p_max, dt_hours)
    outer_loss_max = (
        [0.0] * horizon
        if is_exact_linear
        else _prefix_sum(
            [
                max(
                    _storage_loss_kwh(p_min[t], dt_hours, eta_charge, eta_discharge),
                    _storage_loss_kwh(p_max[t], dt_hours, eta_charge, eta_discharge),
                )
                for t in range(horizon)
            ]
        )
    )
    e_min: list[float] = []
    e_max: list[float] = []
    for t in range(horizon):
        lo_e = max(
            _storage_energy_from_soc_delta(
                feas_min[t + 1] - soc_initial_kwh, eta_charge, eta_discharge
            ),
            cum_p_min[t],
        )
        if is_exact_linear:
            hi_e = min(
                _storage_energy_from_soc_delta(
                    feas_max[t + 1] - soc_initial_kwh, eta_charge, eta_discharge
                ),
                cum_p_max[t],
            )
        else:
            hi_e = min(
                (feas_max[t + 1] - soc_initial_kwh) + outer_loss_max[t],
                cum_p_max[t],
            )
        lo_e, hi_e = (
            (lo_e, hi_e) if lo_e <= hi_e else (0.5 * (lo_e + hi_e), 0.5 * (lo_e + hi_e))
        )
        e_min.append(lo_e)
        e_max.append(hi_e)

    # Construct strictly feasible interior center trajectory (ramp-aware lookahead when needed).
    p_center = _build_storage_center(
        asset_id=asset_id,
        horizon=horizon,
        dt_hours=dt_hours,
        p_min=p_min,
        p_max=p_max,
        feas_min=feas_min,
        feas_max=feas_max,
        soc_min_kwh=soc_min_kwh,
        soc_max_kwh=soc_max_kwh,
        soc_initial_kwh=soc_initial_kwh,
        soc_final_min_kwh=soc_final_min_kwh,
        soc_final_max_kwh=soc_final_max_kwh,
        eta_charge=eta_charge,
        eta_discharge=eta_discharge,
        ramp_up=ramp_up,
        ramp_down=ramp_down,
        p_initial=p_initial,
    )

    p_baseline = (
        list(p_baseline_input) if p_baseline_input is not None else list(p_center)
    )

    # Construct individual guaranteed-feasible inner polytope around p_center.
    e_center = _prefix_sum(p_center, dt_hours)

    if is_exact_linear:
        p_inner_min = list(p_min)
        p_inner_max = list(p_max)
        e_inner_min = list(e_min)
        e_inner_max = list(e_max)
    else:
        # Bidirectional lossy storage: exact worst-case loss budget scaling rho in [0, 1].
        def _lossy_inner_for_rho(
            rho: float,
        ) -> tuple[bool, list[float], list[float], list[float], list[float]]:
            a_ser: list[float] = []
            b_ser: list[float] = []
            loss_max_steps: list[float] = []
            loss_min_steps: list[float] = []
            for t in range(horizon):
                a_t = p_center[t] - rho * (p_center[t] - p_min[t])
                b_t = p_center[t] + rho * (p_max[t] - p_center[t])
                a_ser.append(a_t)
                b_ser.append(b_t)
                la = _storage_loss_kwh(a_t, dt_hours, eta_charge, eta_discharge)
                lb = _storage_loss_kwh(b_t, dt_hours, eta_charge, eta_discharge)
                loss_max_steps.append(max(la, lb))
                if a_t <= 0.0 <= b_t:
                    loss_min_steps.append(0.0)
                else:
                    loss_min_steps.append(min(la, lb))
            cum_lmax = _prefix_sum(loss_max_steps)
            cum_lmin = _prefix_sum(loss_min_steps)
            cum_a = _prefix_sum(a_ser, dt_hours)
            cum_b = _prefix_sum(b_ser, dt_hours)
            ei_min: list[float] = []
            ei_max: list[float] = []
            for t in range(horizon):
                lo_i = max((feas_min[t + 1] - soc_initial_kwh) + cum_lmax[t], cum_a[t])
                hi_i = min((feas_max[t + 1] - soc_initial_kwh) + cum_lmin[t], cum_b[t])
                lo_i = max(lo_i, e_min[t])
                hi_i = min(hi_i, e_max[t])
                tol_e = _tol(max(1.0, abs(e_center[t]), soc_scale))
                if (
                    lo_i > e_center[t] + tol_e
                    or hi_i < e_center[t] - tol_e
                    or lo_i > hi_i + tol_e
                ):
                    return False, [], [], [], []
                lo_i = min(lo_i, e_center[t])
                hi_i = max(hi_i, e_center[t])
                ei_min.append(lo_i)
                ei_max.append(hi_i)
            return True, a_ser, b_ser, ei_min, ei_max

        ok_full, p_in_lo, p_in_hi, e_in_lo, e_in_hi = _lossy_inner_for_rho(1.0)
        if ok_full:
            p_inner_min, p_inner_max, e_inner_min, e_inner_max = (
                p_in_lo,
                p_in_hi,
                e_in_lo,
                e_in_hi,
            )
        else:
            rho_lo = 0.0
            rho_hi = 1.0
            # Guaranteed full-length feasible point-corridor fallback at rho == 0.0.
            best_p_lo = list(p_center)
            best_p_hi = list(p_center)
            best_e_lo = list(e_center)
            best_e_hi = list(e_center)
            ok_zero, z_p_lo, z_p_hi, z_e_lo, z_e_hi = _lossy_inner_for_rho(0.0)
            if ok_zero:
                best_p_lo, best_p_hi, best_e_lo, best_e_hi = (
                    z_p_lo,
                    z_p_hi,
                    z_e_lo,
                    z_e_hi,
                )
            for _ in range(32):
                rho_mid = 0.5 * (rho_lo + rho_hi)
                ok_mid, p_lo_m, p_hi_m, e_lo_m, e_hi_m = _lossy_inner_for_rho(rho_mid)
                if ok_mid:
                    rho_lo = rho_mid
                    best_p_lo, best_p_hi, best_e_lo, best_e_hi = (
                        p_lo_m,
                        p_hi_m,
                        e_lo_m,
                        e_hi_m,
                    )
                else:
                    rho_hi = rho_mid
            p_inner_min, p_inner_max, e_inner_min, e_inner_max = (
                best_p_lo,
                best_p_hi,
                best_e_lo,
                best_e_hi,
            )

    flex_up = [max(0.0, p_max[t] - p_baseline[t]) for t in range(horizon)]
    flex_down = [max(0.0, p_baseline[t] - p_min[t]) for t in range(horizon)]
    flex_volume_kwh = math.fsum(
        (p_max[t] - p_min[t]) * dt_hours for t in range(horizon)
    )
    energy_band_widths = [max(0.0, e_max[t] - e_min[t]) for t in range(horizon)]
    max_energy_band_kwh = max(energy_band_widths, default=0.0)
    mean_energy_band_kwh = math.fsum(energy_band_widths) / horizon

    physics: dict[str, Any] = {
        "kind": "storage",
        "asset_type": asset_type,
        "soc_min_kwh": soc_min_kwh,
        "soc_max_kwh": soc_max_kwh,
        "soc_initial_kwh": soc_initial_kwh,
        "soc_final_min_kwh": soc_final_min_kwh,
        "soc_final_max_kwh": soc_final_max_kwh,
        "eta_charge": eta_charge,
        "eta_discharge": eta_discharge,
        "state_min": feas_min,
        "state_max": feas_max,
        "energy_constrained": True,
    }
    if connected is not None:
        physics["connected"] = list(connected)

    env: dict[str, Any] = {
        "asset_id": asset_id,
        "asset_type": asset_type,
        "sign_convention": SIGN_CONVENTION,
        "horizon": horizon,
        "dt_hours": dt_hours,
        "p_min_kw": p_min,
        "p_max_kw": p_max,
        "e_min_kwh": e_min,
        "e_max_kwh": e_max,
        "p_inner_min_kw": p_inner_min,
        "p_inner_max_kw": p_inner_max,
        "e_inner_min_kwh": e_inner_min,
        "e_inner_max_kwh": e_inner_max,
        "p_center_kw": p_center,
        "p_baseline_kw": p_baseline,
        "flex_up_kw": flex_up,
        "flex_down_kw": flex_down,
        "flex_volume_kwh": flex_volume_kwh,
        "energy_flex_volume_kwh": max_energy_band_kwh,
        "mean_energy_band_kwh": mean_energy_band_kwh,
        "ramp_up_kw_per_step": ramp_up,
        "ramp_down_kw_per_step": ramp_down,
        "p_initial_kw": p_initial,
        "sigma_kw": sigma_kw,
        "feasible": True,
        "physics": physics,
    }
    if p_baseline_input is not None:
        _verify_explicit_baseline_or_raise(env, p_baseline)
    return env


def _verify_explicit_baseline_or_raise(
    env: dict[str, Any],
    p_baseline: list[float],
) -> None:
    """Validate an explicit ``p_baseline_kw`` against exact asset physics."""
    _, viol = _audit_asset_dispatch(env, p_baseline)
    asset_id = str(env["asset_id"])
    if viol["max_power_violation_kw"] > 0.0:
        raise ValueError(
            f"{asset_id}: p_baseline_kw violates power bounds by {viol['max_power_violation_kw']:.6f} kW"
        )
    if viol["max_ramp_violation_kw"] > 0.0:
        raise ValueError(
            f"{asset_id}: p_baseline_kw violates ramp limits by {viol['max_ramp_violation_kw']:.6f} kW"
        )
    if viol["max_energy_violation_kwh"] > 0.0:
        raise ValueError(
            f"{asset_id}: p_baseline_kw violates energy/state bounds by {viol['max_energy_violation_kwh']:.6f} kWh"
        )


# ---------------------------------------------------------------------------
# HEAT_PUMP_TCL exact first-order RC physics helper
# ---------------------------------------------------------------------------


def _build_heat_pump_envelope(
    *,
    asset_id: str,
    horizon: int,
    dt_hours: float,
    thermal_capacitance: float,
    thermal_conductance: float,
    cop: float,
    p_elec_min_kw: float,
    p_elec_max_kw: float,
    outdoor_temp_c: list[float],
    t_min_c: float,
    t_max_c: float,
    t_initial_c: float,
    ramp_up: float | None,
    ramp_down: float | None,
    p_initial: float | None,
    p_baseline_input: list[float] | None,
    sigma_kw: list[float],
) -> dict[str, Any]:
    """Construct exact outer + Abel-bounded inner envelope for HEAT_PUMP_TCL."""
    p_min_raw = [p_elec_min_kw] * horizon
    p_max_raw = [p_elec_max_kw] * horizon
    p_min, p_max = _tighten_power_bounds_for_ramps(
        p_min_raw, p_max_raw, ramp_up, ramp_down, p_initial
    )

    # Exact ZOH RC discretization: T[t+1] = a*T[t] + (1 - a)*T_out[t] + b*p[t].
    tau_hours = thermal_capacitance / thermal_conductance
    a_decay = math.exp(-dt_hours / tau_hours)
    b_gain = (1.0 - a_decay) * (cop / thermal_conductance)
    temp_scale = max(1.0, abs(t_max_c), abs(t_min_c), abs(t_initial_c))

    # Forward reachable temperature tunnel.
    fwd_min = [t_initial_c] * (horizon + 1)
    fwd_max = [t_initial_c] * (horizon + 1)
    for t in range(horizon):
        t_lo = (
            a_decay * fwd_min[t]
            + (1.0 - a_decay) * outdoor_temp_c[t]
            + b_gain * p_min[t]
        )
        t_hi = (
            a_decay * fwd_max[t]
            + (1.0 - a_decay) * outdoor_temp_c[t]
            + b_gain * p_max[t]
        )
        fwd_min[t + 1], fwd_max[t + 1] = _snap_interval(
            max(t_min_c, t_lo),
            min(t_max_c, t_hi),
            temp_scale,
            f"{asset_id}: thermal comfort band [{t_min_c}, {t_max_c}] C unreachable at step {t}",
        )

    # Backward reachable temperature tunnel.
    feas_min = list(fwd_min)
    feas_max = list(fwd_max)
    for t in range(horizon - 1, -1, -1):
        t_prev_lo = (
            feas_min[t + 1] - (1.0 - a_decay) * outdoor_temp_c[t] - b_gain * p_max[t]
        ) / a_decay
        t_prev_hi = (
            feas_max[t + 1] - (1.0 - a_decay) * outdoor_temp_c[t] - b_gain * p_min[t]
        ) / a_decay
        feas_min[t], feas_max[t] = _snap_interval(
            max(feas_min[t], t_prev_lo),
            min(feas_max[t], t_prev_hi),
            temp_scale,
            f"{asset_id}: infeasible backward thermal corridor at step {t}",
        )

    # Tighten per-step power bounds using 1-step thermal reachability, then re-enforce ramp closure.
    for t in range(horizon):
        p_lo_step = (
            feas_min[t + 1]
            - a_decay * feas_max[t]
            - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        p_hi_step = (
            feas_max[t + 1]
            - a_decay * feas_min[t]
            - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        lo_p = max(p_min[t], p_lo_step)
        hi_p = min(p_max[t], p_hi_step)
        p_min[t], p_max[t] = (
            (lo_p, hi_p) if lo_p <= hi_p else (0.5 * (lo_p + hi_p), 0.5 * (lo_p + hi_p))
        )
    p_min, p_max = _tighten_power_bounds_for_ramps(
        p_min, p_max, ramp_up, ramp_down, p_initial
    )

    # Exact outer cumulative electrical energy bounds via pointwise min/max T trajectories.
    p_lo_traj: list[float] = []
    t_cur = t_initial_c
    for t in range(horizon):
        p_req = (
            feas_min[t + 1] - a_decay * t_cur - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        p_val = _clamp(p_req, p_min[t], p_max[t])
        p_lo_traj.append(p_val)
        t_cur = a_decay * t_cur + (1.0 - a_decay) * outdoor_temp_c[t] + b_gain * p_val

    p_hi_traj: list[float] = []
    t_cur = t_initial_c
    for t in range(horizon):
        p_req = (
            feas_max[t + 1] - a_decay * t_cur - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        p_val = _clamp(p_req, p_min[t], p_max[t])
        p_hi_traj.append(p_val)
        t_cur = a_decay * t_cur + (1.0 - a_decay) * outdoor_temp_c[t] + b_gain * p_val

    e_min = _prefix_sum(p_lo_traj, dt_hours)
    e_max = _prefix_sum(p_hi_traj, dt_hours)
    for t in range(horizon):
        if e_min[t] > e_max[t]:
            mid = 0.5 * (e_min[t] + e_max[t])
            e_min[t], e_max[t] = mid, mid

    # Feasible interior center trajectory targeting midpoint of comfort corridor (with ramp braking).
    p_center: list[float] = []
    t_center: list[float] = [t_initial_c]
    t_cur = t_initial_c
    prev_p = p_initial
    for t in range(horizon):
        lo_t = p_min[t]
        hi_t = p_max[t]
        if prev_p is not None:
            if ramp_down is not None:
                lo_t = max(lo_t, prev_p - ramp_down)
            if ramp_up is not None:
                hi_t = min(hi_t, prev_p + ramp_up)
        p_need_min = (
            feas_min[t + 1] - a_decay * t_cur - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        p_need_max = (
            feas_max[t + 1] - a_decay * t_cur - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        lo_t, hi_t = _snap_interval(
            max(lo_t, p_need_min),
            min(hi_t, p_need_max),
            max(1.0, abs(p_min[t]), abs(p_max[t])),
            f"{asset_id}: ramp limits make thermal comfort band unreachable at step {t}",
        )
        lo_t, hi_t = _thermal_ramp_continuation_bounds(
            t=t,
            t_cur=t_cur,
            lo_init=lo_t,
            hi_init=hi_t,
            p_min=p_min,
            p_max=p_max,
            state_min=feas_min,
            state_max=feas_max,
            t_min_c=t_min_c,
            t_max_c=t_max_c,
            a_decay=a_decay,
            b_gain=b_gain,
            outdoor_temp_c=outdoor_temp_c,
            ramp_up=ramp_up,
            ramp_down=ramp_down,
        )
        t_mid = 0.5 * (feas_min[t + 1] + feas_max[t + 1])
        p_target = (
            t_mid - a_decay * t_cur - (1.0 - a_decay) * outdoor_temp_c[t]
        ) / b_gain
        p_chosen = _clamp(p_target, lo_t, hi_t)
        p_center.append(p_chosen)
        t_cur = (
            a_decay * t_cur + (1.0 - a_decay) * outdoor_temp_c[t] + b_gain * p_chosen
        )
        t_center.append(t_cur)
        prev_p = p_chosen

    p_baseline = (
        list(p_baseline_input) if p_baseline_input is not None else list(p_center)
    )

    # Non-collapsing Abel-identity inner cumulative energy band around p_center.
    # For any U[k] in [-v_lo[k], +v_hi[k]] (where U[k] = sum_{j<=k} (p[j]-p_center[j])),
    # sum_{j<=t} a^{t-j} delta[j] = U[t] - (1-a) sum_{k<t} a^{t-1-k} U[k].
    # Thus keeping v_hi[t] + A_lo[t] <= M_hi[t] and v_lo[t] + A_hi[t] <= M_lo[t]
    # guarantees T[t+1] in [t_min_c, t_max_c] for ALL t up to infinite horizon!
    m_lo = [
        max(0.0, (t_center[t + 1] - feas_min[t + 1]) / b_gain) for t in range(horizon)
    ]
    m_hi = [
        max(0.0, (feas_max[t + 1] - t_center[t + 1]) / b_gain) for t in range(horizon)
    ]

    # Backward suffix minima for j > k.
    f_lo = [math.inf] * horizon
    f_hi = [math.inf] * horizon
    for k in range(horizon - 2, -1, -1):
        f_lo[k] = min(m_lo[k + 1], f_lo[k + 1])
        f_hi[k] = min(m_hi[k + 1], f_hi[k + 1])

    v_lo: list[float] = [0.0] * horizon
    v_hi: list[float] = [0.0] * horizon
    acc_lo = 0.0
    acc_hi = 0.0
    for t in range(horizon):
        v_hi_t = max(0.0, min(m_hi[t] - acc_lo, 0.5 * f_lo[t]))
        v_lo_t = max(0.0, min(m_lo[t] - acc_hi, 0.5 * f_hi[t]))
        v_hi[t] = v_hi_t
        v_lo[t] = v_lo_t
        acc_lo = a_decay * acc_lo + (1.0 - a_decay) * v_lo_t
        acc_hi = a_decay * acc_hi + (1.0 - a_decay) * v_hi_t

    e_center = _prefix_sum(p_center, dt_hours)
    e_inner_min: list[float] = []
    e_inner_max: list[float] = []
    for t in range(horizon):
        lo_i = max(e_min[t], e_center[t] - v_lo[t] * dt_hours)
        hi_i = min(e_max[t], e_center[t] + v_hi[t] * dt_hours)
        lo_i = min(lo_i, e_center[t])
        hi_i = max(hi_i, e_center[t])
        e_inner_min.append(lo_i)
        e_inner_max.append(hi_i)

    flex_up = [max(0.0, p_max[t] - p_baseline[t]) for t in range(horizon)]
    flex_down = [max(0.0, p_baseline[t] - p_min[t]) for t in range(horizon)]
    flex_volume_kwh = math.fsum(
        (p_max[t] - p_min[t]) * dt_hours for t in range(horizon)
    )
    energy_band_widths = [max(0.0, e_max[t] - e_min[t]) for t in range(horizon)]
    max_energy_band_kwh = max(energy_band_widths, default=0.0)
    mean_energy_band_kwh = math.fsum(energy_band_widths) / horizon

    physics: dict[str, Any] = {
        "kind": "thermal_rc",
        "asset_type": "HEAT_PUMP_TCL",
        "thermal_capacitance_kwh_per_c": thermal_capacitance,
        "thermal_conductance_kw_per_c": thermal_conductance,
        "cop": cop,
        "a_decay": a_decay,
        "b_gain": b_gain,
        "outdoor_temp_c": outdoor_temp_c,
        "t_min_c": t_min_c,
        "t_max_c": t_max_c,
        "t_initial_c": t_initial_c,
        "state_min": feas_min,
        "state_max": feas_max,
        "energy_constrained": True,
    }

    env: dict[str, Any] = {
        "asset_id": asset_id,
        "asset_type": "HEAT_PUMP_TCL",
        "sign_convention": SIGN_CONVENTION,
        "horizon": horizon,
        "dt_hours": dt_hours,
        "p_min_kw": p_min,
        "p_max_kw": p_max,
        "e_min_kwh": e_min,
        "e_max_kwh": e_max,
        "p_inner_min_kw": list(p_min),
        "p_inner_max_kw": list(p_max),
        "e_inner_min_kwh": e_inner_min,
        "e_inner_max_kwh": e_inner_max,
        "p_center_kw": p_center,
        "p_baseline_kw": p_baseline,
        "flex_up_kw": flex_up,
        "flex_down_kw": flex_down,
        "flex_volume_kwh": flex_volume_kwh,
        "energy_flex_volume_kwh": max_energy_band_kwh,
        "mean_energy_band_kwh": mean_energy_band_kwh,
        "ramp_up_kw_per_step": ramp_up,
        "ramp_down_kw_per_step": ramp_down,
        "p_initial_kw": p_initial,
        "sigma_kw": sigma_kw,
        "feasible": True,
        "physics": physics,
    }
    if p_baseline_input is not None:
        _verify_explicit_baseline_or_raise(env, p_baseline)
    return env


# ---------------------------------------------------------------------------
# CURTAILABLE_PV helper
# ---------------------------------------------------------------------------


def _build_pv_envelope(
    *,
    asset_id: str,
    horizon: int,
    dt_hours: float,
    available_pv_kw: list[float],
    ramp_up: float | None,
    ramp_down: float | None,
    p_initial: float | None,
    p_baseline_input: list[float] | None,
    sigma_kw: list[float],
) -> dict[str, Any]:
    """Construct exact power/energy envelope for CURTAILABLE_PV."""
    p_min_raw = [-val for val in available_pv_kw]
    p_max_raw = [0.0] * horizon
    p_min, p_max = _tighten_power_bounds_for_ramps(
        p_min_raw, p_max_raw, ramp_up, ramp_down, p_initial
    )

    e_min = _prefix_sum(p_min, dt_hours)
    e_max = _prefix_sum(p_max, dt_hours)

    # Interior feasible center trajectory (midpoint of [-available, 0], ramp-safe).
    p_center: list[float] = []
    prev_p = p_initial
    for t in range(horizon):
        lo_t = p_min[t]
        hi_t = p_max[t]
        if prev_p is not None:
            if ramp_down is not None:
                lo_t = max(lo_t, prev_p - ramp_down)
            if ramp_up is not None:
                hi_t = min(hi_t, prev_p + ramp_up)
        p_chosen = _clamp(0.5 * (p_min[t] + p_max[t]), lo_t, hi_t)
        p_center.append(p_chosen)
        prev_p = p_chosen

    if p_baseline_input is not None:
        p_baseline = list(p_baseline_input)
    else:
        # Natural PV baseline: full available export (projected for ramps if any).
        p_baseline = []
        prev = p_initial
        for t in range(horizon):
            lo_t = p_min[t]
            hi_t = p_max[t]
            if prev is not None:
                if ramp_down is not None:
                    lo_t = max(lo_t, prev - ramp_down)
                if ramp_up is not None:
                    hi_t = min(hi_t, prev + ramp_up)
            p_chosen = _clamp(p_min[t], lo_t, hi_t)
            p_baseline.append(p_chosen)
            prev = p_chosen

    flex_up = [max(0.0, p_max[t] - p_baseline[t]) for t in range(horizon)]
    flex_down = [max(0.0, p_baseline[t] - p_min[t]) for t in range(horizon)]
    flex_volume_kwh = math.fsum(
        (p_max[t] - p_min[t]) * dt_hours for t in range(horizon)
    )
    energy_band_widths = [max(0.0, e_max[t] - e_min[t]) for t in range(horizon)]
    max_energy_band_kwh = max(energy_band_widths, default=0.0)
    mean_energy_band_kwh = math.fsum(energy_band_widths) / horizon

    physics: dict[str, Any] = {
        "kind": "pv",
        "asset_type": "CURTAILABLE_PV",
        "available_pv_kw": available_pv_kw,
        "energy_constrained": False,
    }

    env: dict[str, Any] = {
        "asset_id": asset_id,
        "asset_type": "CURTAILABLE_PV",
        "sign_convention": SIGN_CONVENTION,
        "horizon": horizon,
        "dt_hours": dt_hours,
        "p_min_kw": p_min,
        "p_max_kw": p_max,
        "e_min_kwh": e_min,
        "e_max_kwh": e_max,
        "p_inner_min_kw": list(p_min),
        "p_inner_max_kw": list(p_max),
        "e_inner_min_kwh": list(e_min),
        "e_inner_max_kwh": list(e_max),
        "p_center_kw": p_center,
        "p_baseline_kw": p_baseline,
        "flex_up_kw": flex_up,
        "flex_down_kw": flex_down,
        "flex_volume_kwh": flex_volume_kwh,
        "energy_flex_volume_kwh": max_energy_band_kwh,
        "mean_energy_band_kwh": mean_energy_band_kwh,
        "ramp_up_kw_per_step": ramp_up,
        "ramp_down_kw_per_step": ramp_down,
        "p_initial_kw": p_initial,
        "sigma_kw": sigma_kw,
        "feasible": True,
        "physics": physics,
    }
    if p_baseline_input is not None:
        _verify_explicit_baseline_or_raise(env, p_baseline)
    return env


# ---------------------------------------------------------------------------
# Public Entrypoint 1: Individual DER Flexibility Envelope
# ---------------------------------------------------------------------------


def build_der_flexibility_envelope(params: dict[str, Any]) -> dict[str, Any]:
    """Build the flexibility envelope for a single DER asset.

    Supports ``BESS``, ``EV_V2G``, ``HEAT_PUMP_TCL``, and ``CURTAILABLE_PV``
    under the ``"load_positive"`` sign convention (``p_kw > 0`` import/charge,
    ``p_kw < 0`` export/discharge). Raises ``ValueError`` on invalid parameters
    or infeasible asset constraints.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be a dict")

    raw_type = params.get("asset_type")
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise ValueError("asset_type must be a non-empty string")
    asset_type = raw_type.strip().upper()
    if asset_type not in SUPPORTED_ASSET_TYPES:
        raise ValueError(
            f"Unsupported asset_type '{raw_type}'; expected one of {sorted(SUPPORTED_ASSET_TYPES)}"
        )

    raw_id = params.get("asset_id")
    if raw_id is None:
        asset_id = f"{asset_type.lower()}_0"
    elif isinstance(raw_id, str) and raw_id.strip():
        asset_id = raw_id.strip()
    else:
        raise ValueError("asset_id must be a non-empty string")

    dt_hours = _validate_float(
        params.get("dt_hours", 1.0), "dt_hours", min_val=0.0, strict_min=True
    )
    ramp_up = _validate_optional_float(
        params.get("ramp_up_kw_per_step"), "ramp_up_kw_per_step", min_val=0.0
    )
    ramp_down = _validate_optional_float(
        params.get("ramp_down_kw_per_step"), "ramp_down_kw_per_step", min_val=0.0
    )
    p_initial = _validate_optional_float(params.get("p_initial_kw"), "p_initial_kw")

    # Resolve horizon from explicit parameter or time-series inputs.
    explicit_horizon = params.get("horizon")
    horizon: int
    if explicit_horizon is not None:
        horizon = _validate_int(explicit_horizon, "horizon", min_val=1)
    elif asset_type == "CURTAILABLE_PV" and "available_pv_kw" in params:
        avail_raw = params["available_pv_kw"]
        if not isinstance(avail_raw, (list, tuple)) or len(avail_raw) == 0:
            raise ValueError("available_pv_kw must be a non-empty list")
        horizon = len(avail_raw)
    elif asset_type == "HEAT_PUMP_TCL" and "outdoor_temp_c" in params:
        temp_raw = params["outdoor_temp_c"]
        if not isinstance(temp_raw, (list, tuple)) or len(temp_raw) == 0:
            raise ValueError("outdoor_temp_c must be a non-empty list")
        horizon = len(temp_raw)
    elif asset_type == "EV_V2G" and "connected" in params:
        conn_raw = params["connected"]
        if not isinstance(conn_raw, (list, tuple)) or len(conn_raw) == 0:
            raise ValueError("connected must be a non-empty list")
        horizon = len(conn_raw)
    else:
        raise ValueError(f"{asset_id}: horizon must be provided as a positive integer")

    sigma_kw = _validate_sigma_series(params.get("sigma_kw"), "sigma_kw", horizon)
    raw_baseline = params.get("p_baseline_kw")
    p_baseline_input = (
        _validate_float_series(raw_baseline, "p_baseline_kw", expected_len=horizon)
        if raw_baseline is not None
        else None
    )

    if asset_type == "BESS":
        p_ch_max = _validate_float(
            params.get("p_charge_max_kw"), "p_charge_max_kw", min_val=0.0
        )
        p_dis_max = _validate_float(
            params.get("p_discharge_max_kw"), "p_discharge_max_kw", min_val=0.0
        )
        soc_min = _validate_float(
            params.get("soc_min_kwh", 0.0), "soc_min_kwh", min_val=0.0
        )
        soc_max = _validate_float(
            params.get("soc_max_kwh"), "soc_max_kwh", min_val=soc_min
        )
        soc_init = _validate_float(
            params.get("soc_initial_kwh"),
            "soc_initial_kwh",
            min_val=soc_min,
            max_val=soc_max,
        )
        soc_f_min = _validate_float(
            params.get("soc_final_min_kwh", soc_min)
            if params.get("soc_final_min_kwh") is not None
            else soc_min,
            "soc_final_min_kwh",
            min_val=soc_min,
            max_val=soc_max,
        )
        soc_f_max = _validate_float(
            params.get("soc_final_max_kwh", soc_max)
            if params.get("soc_final_max_kwh") is not None
            else soc_max,
            "soc_final_max_kwh",
            min_val=soc_f_min,
            max_val=soc_max,
        )
        eta_c = _validate_float(
            params.get("eta_charge", 1.0),
            "eta_charge",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
        )
        eta_d = _validate_float(
            params.get("eta_discharge", 1.0),
            "eta_discharge",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
        )
        return _build_storage_envelope(
            asset_id=asset_id,
            asset_type="BESS",
            horizon=horizon,
            dt_hours=dt_hours,
            p_min_raw=[-p_dis_max] * horizon,
            p_max_raw=[p_ch_max] * horizon,
            soc_min_kwh=soc_min,
            soc_max_kwh=soc_max,
            soc_initial_kwh=soc_init,
            soc_final_min_kwh=soc_f_min,
            soc_final_max_kwh=soc_f_max,
            eta_charge=eta_c,
            eta_discharge=eta_d,
            ramp_up=ramp_up,
            ramp_down=ramp_down,
            p_initial=p_initial,
            p_baseline_input=p_baseline_input,
            sigma_kw=sigma_kw,
        )

    if asset_type == "EV_V2G":
        p_ch_max = _validate_float(
            params.get("p_charge_max_kw"), "p_charge_max_kw", min_val=0.0
        )
        p_v2g_max = _validate_float(
            params.get("p_v2g_max_kw", 0.0), "p_v2g_max_kw", min_val=0.0
        )
        raw_cap = params.get("battery_capacity_kwh")
        raw_soc_max = params.get("soc_max_kwh")
        if raw_cap is not None:
            cap = _validate_float(
                raw_cap, "battery_capacity_kwh", min_val=0.0, strict_min=True
            )
            soc_min = _validate_float(
                params.get("soc_min_kwh", 0.0), "soc_min_kwh", min_val=0.0, max_val=cap
            )
            soc_max = _validate_float(
                raw_soc_max if raw_soc_max is not None else cap,
                "soc_max_kwh",
                min_val=soc_min,
                max_val=cap,
            )
        else:
            soc_min = _validate_float(
                params.get("soc_min_kwh", 0.0), "soc_min_kwh", min_val=0.0
            )
            soc_max = _validate_float(raw_soc_max, "soc_max_kwh", min_val=soc_min)

        raw_init = (
            params["soc_initial_kwh"]
            if "soc_initial_kwh" in params
            else params.get("arrival_soc_kwh")
        )
        soc_init = _validate_float(
            raw_init, "soc_initial_kwh", min_val=soc_min, max_val=soc_max
        )

        if "target_soc_kwh" in params and params["target_soc_kwh"] is not None:
            raw_target = params["target_soc_kwh"]
        elif (
            "departure_soc_min_kwh" in params
            and params["departure_soc_min_kwh"] is not None
        ):
            raw_target = params["departure_soc_min_kwh"]
        else:
            raw_target = soc_init
        target_soc = _validate_float(
            raw_target, "target_soc_kwh", min_val=soc_min, max_val=soc_max
        )
        dep_soc_max = _validate_float(
            params.get("departure_soc_max_kwh", soc_max)
            if params.get("departure_soc_max_kwh") is not None
            else soc_max,
            "departure_soc_max_kwh",
            min_val=target_soc,
            max_val=soc_max,
        )
        eta_c = _validate_float(
            params.get("eta_charge", 1.0),
            "eta_charge",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
        )
        eta_d = _validate_float(
            params.get("eta_discharge", 1.0),
            "eta_discharge",
            min_val=0.0,
            max_val=1.0,
            strict_min=True,
        )

        if "connected" in params and params["connected"] is not None:
            connected = _validate_bool_series(
                params["connected"], "connected", expected_len=horizon
            )
        elif "arrival_step" in params and "departure_step" in params:
            arr = _validate_int(
                params["arrival_step"], "arrival_step", min_val=0, max_val=horizon
            )
            dep = _validate_int(
                params["departure_step"], "departure_step", min_val=arr, max_val=horizon
            )
            connected = [arr <= t < dep for t in range(horizon)]
        else:
            raise ValueError(
                f"{asset_id}: EV_V2G requires either 'connected' bool mask or 'arrival_step' and 'departure_step'"
            )

        p_min_raw = [-p_v2g_max if is_conn else 0.0 for is_conn in connected]
        p_max_raw = [p_ch_max if is_conn else 0.0 for is_conn in connected]
        return _build_storage_envelope(
            asset_id=asset_id,
            asset_type="EV_V2G",
            horizon=horizon,
            dt_hours=dt_hours,
            p_min_raw=p_min_raw,
            p_max_raw=p_max_raw,
            soc_min_kwh=soc_min,
            soc_max_kwh=soc_max,
            soc_initial_kwh=soc_init,
            soc_final_min_kwh=target_soc,
            soc_final_max_kwh=dep_soc_max,
            eta_charge=eta_c,
            eta_discharge=eta_d,
            ramp_up=ramp_up,
            ramp_down=ramp_down,
            p_initial=p_initial,
            p_baseline_input=p_baseline_input,
            sigma_kw=sigma_kw,
            connected=connected,
        )

    if asset_type == "HEAT_PUMP_TCL":
        c_th = _validate_float(
            params.get("thermal_capacitance_kwh_per_c"),
            "thermal_capacitance_kwh_per_c",
            min_val=0.0,
            strict_min=True,
        )
        g_th = _validate_float(
            params.get("thermal_conductance_kw_per_c"),
            "thermal_conductance_kw_per_c",
            min_val=0.0,
            strict_min=True,
        )
        cop = _validate_float(params.get("cop"), "cop", min_val=0.0, strict_min=True)
        p_elec_max = _validate_float(
            params.get("p_elec_max_kw"), "p_elec_max_kw", min_val=0.0
        )
        p_elec_min = _validate_float(
            params.get("p_elec_min_kw", 0.0),
            "p_elec_min_kw",
            min_val=0.0,
            max_val=p_elec_max,
        )
        outdoor_temp_c = _validate_float_series(
            params.get("outdoor_temp_c"), "outdoor_temp_c", expected_len=horizon
        )
        t_min_c = _validate_float(params.get("t_min_c"), "t_min_c")
        t_max_c = _validate_float(params.get("t_max_c"), "t_max_c", min_val=t_min_c)
        t_initial_c = _validate_float(
            params.get("t_initial_c"), "t_initial_c", min_val=t_min_c, max_val=t_max_c
        )
        return _build_heat_pump_envelope(
            asset_id=asset_id,
            horizon=horizon,
            dt_hours=dt_hours,
            thermal_capacitance=c_th,
            thermal_conductance=g_th,
            cop=cop,
            p_elec_min_kw=p_elec_min,
            p_elec_max_kw=p_elec_max,
            outdoor_temp_c=outdoor_temp_c,
            t_min_c=t_min_c,
            t_max_c=t_max_c,
            t_initial_c=t_initial_c,
            ramp_up=ramp_up,
            ramp_down=ramp_down,
            p_initial=p_initial,
            p_baseline_input=p_baseline_input,
            sigma_kw=sigma_kw,
        )

    # CURTAILABLE_PV
    available_pv_kw = _validate_float_series(
        params.get("available_pv_kw"),
        "available_pv_kw",
        expected_len=horizon,
        min_val=0.0,
    )
    return _build_pv_envelope(
        asset_id=asset_id,
        horizon=horizon,
        dt_hours=dt_hours,
        available_pv_kw=available_pv_kw,
        ramp_up=ramp_up,
        ramp_down=ramp_down,
        p_initial=p_initial,
        p_baseline_input=p_baseline_input,
        sigma_kw=sigma_kw,
    )


# ---------------------------------------------------------------------------
# Envelope normalization & inner candidate evaluation helpers
# ---------------------------------------------------------------------------


def _ensure_envelopes(raw_items: Any) -> list[dict[str, Any]]:
    """Normalize a list of DER specs or pre-built envelopes and verify consistency."""
    if not isinstance(raw_items, (list, tuple)) or len(raw_items) == 0:
        raise ValueError(
            "ders must be a non-empty list of DER specifications or envelopes"
        )

    envelopes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            raise ValueError(f"ders[{idx}] must be a dict")
        if "physics" in item and "p_inner_min_kw" in item and "e_inner_min_kwh" in item:
            env = item
        else:
            spec = dict(item)
            if "asset_id" not in spec:
                asset_tag = str(spec.get("asset_type", "der")).strip().lower()
                spec["asset_id"] = f"{asset_tag}_{idx}"
            env = build_der_flexibility_envelope(spec)

        aid = str(env["asset_id"])
        if aid in seen_ids:
            raise ValueError(f"Duplicate asset_id '{aid}' in DER portfolio")
        seen_ids.add(aid)
        envelopes.append(env)

    horizon = int(envelopes[0]["horizon"])
    dt_hours = float(envelopes[0]["dt_hours"])
    for env in envelopes[1:]:
        if int(env["horizon"]) != horizon:
            raise ValueError(
                f"Mismatched horizon for '{env['asset_id']}': {env['horizon']} != {horizon}"
            )
        if not _is_close(float(env["dt_hours"]), dt_hours, scale=max(1.0, dt_hours)):
            raise ValueError(
                f"Mismatched dt_hours for '{env['asset_id']}': {env['dt_hours']} != {dt_hours}"
            )
    return envelopes


def _evaluate_inner_policy(
    *,
    policy_name: str,
    weights: list[list[float]],
    envelopes: list[dict[str, Any]],
    p_center_agg: list[float],
    e_center_agg: list[float],
    p_outer_min: list[float],
    p_outer_max: list[float],
    e_outer_min: list[float],
    e_outer_max: list[float],
    p_dn_i: list[list[float]],
    p_up_i: list[list[float]],
    e_dn_i: list[list[float]],
    e_up_i: list[list[float]],
    r_dn_i: list[list[float | None]],
    r_up_i: list[list[float | None]],
    energy_constrained: list[bool],
    dt_hours: float,
) -> dict[str, Any]:
    """Build provably disaggregatable inner bounds for a weight schedule ``w[i][t]``."""
    m = len(envelopes)
    n = len(p_center_agg)

    # 1. Power deviation bounds: min_{i: w_i[t] > 0} margin_i[t] / w_i[t].
    p_dn_in: list[float] = [0.0] * n
    p_up_in: list[float] = [0.0] * n
    for t in range(n):
        w_sum = math.fsum(weights[i][t] for i in range(m))
        if w_sum <= 1e-15:
            p_dn_in[t] = 0.0
            p_up_in[t] = 0.0
            continue
        dn_val = math.inf
        up_val = math.inf
        for i in range(m):
            w = weights[i][t]
            if w > 0.0:
                dn_val = min(dn_val, p_dn_i[i][t] / w)
                up_val = min(up_val, p_up_i[i][t] / w)
        p_dn_in[t] = 0.0 if not math.isfinite(dn_val) else max(0.0, dn_val)
        p_up_in[t] = 0.0 if not math.isfinite(up_val) else max(0.0, up_val)

    # 2. Ramp feasibility adjustment for weight transitions (if any asset has ramps).
    # For t >= 1: delta_i[t] - delta_i[t-1] = w_i[t]*(dP[t]-dP[t-1]) + (w_i[t]-w_i[t-1])*dP[t-1].
    for t in range(1, n):
        for i in range(m):
            w_cur = weights[i][t]
            w_prev = weights[i][t - 1]
            dw = w_cur - w_prev
            if dw == 0.0:
                continue
            r_up_t = r_up_i[i][t]
            r_dn_t = r_dn_i[i][t]
            if r_up_t is None and r_dn_t is None:
                continue
            if w_cur == 0.0:
                # Asset exits: -w_prev * dP[t-1] in [-r_dn_t, r_up_t].
                if r_dn_t is not None:
                    p_up_in[t - 1] = min(p_up_in[t - 1], r_dn_t / w_prev)
                if r_up_t is not None:
                    p_dn_in[t - 1] = min(p_dn_in[t - 1], r_up_t / w_prev)
            elif w_prev == 0.0:
                # Asset enters from 0: w_cur * dP[t] in [-r_dn_t, r_up_t].
                if r_up_t is not None:
                    p_up_in[t] = min(p_up_in[t], r_up_t / w_cur)
                if r_dn_t is not None:
                    p_dn_in[t] = min(p_dn_in[t], r_dn_t / w_cur)
            else:
                abs_dw = abs(dw)
                if dw > 0.0:
                    if r_up_t is not None:
                        p_up_in[t - 1] = min(p_up_in[t - 1], (0.5 * r_up_t) / abs_dw)
                    if r_dn_t is not None:
                        p_dn_in[t - 1] = min(p_dn_in[t - 1], (0.5 * r_dn_t) / abs_dw)
                else:
                    if r_dn_t is not None:
                        p_up_in[t - 1] = min(p_up_in[t - 1], (0.5 * r_dn_t) / abs_dw)
                    if r_up_t is not None:
                        p_dn_in[t - 1] = min(p_dn_in[t - 1], (0.5 * r_up_t) / abs_dw)

    # Compute exact aggregate deviation ramp bounds for t >= 1.
    delta_r_up: list[float | None] = [None] * n
    delta_r_dn: list[float | None] = [None] * n
    for t in range(1, n):
        rup_agg: float | None = None
        rdn_agg: float | None = None
        for i in range(m):
            w = weights[i][t]
            w_prev = weights[i][t - 1]
            if w <= 0.0 or w_prev <= 0.0:
                continue
            dw = w - w_prev
            shift_up = max(dw * p_up_in[t - 1], -dw * p_dn_in[t - 1], 0.0)
            shift_dn = max(-dw * p_up_in[t - 1], dw * p_dn_in[t - 1], 0.0)
            r_up_t = r_up_i[i][t]
            r_dn_t = r_dn_i[i][t]
            if r_up_t is not None:
                cand_up = max(0.0, (r_up_t - shift_up) / w)
                rup_agg = cand_up if rup_agg is None else min(rup_agg, cand_up)
            if r_dn_t is not None:
                cand_dn = max(0.0, (r_dn_t - shift_dn) / w)
                rdn_agg = cand_dn if rdn_agg is None else min(rdn_agg, cand_dn)
        delta_r_up[t] = rup_agg
        delta_r_dn[t] = rdn_agg

    # 3. Energy deviation bounds via pointwise cap + exact Abel summation-by-parts scaling.
    cum_p_dn = _prefix_sum(p_dn_in, dt_hours)
    cum_p_up = _prefix_sum(p_up_in, dt_hours)
    e_dn_0: list[float] = [0.0] * n
    e_up_0: list[float] = [0.0] * n
    for t in range(n):
        outer_dn_t = max(0.0, e_center_agg[t] - e_outer_min[t])
        outer_up_t = max(0.0, e_outer_max[t] - e_center_agg[t])
        dn_cap = min(outer_dn_t, cum_p_dn[t])
        up_cap = min(outer_up_t, cum_p_up[t])
        for i in range(m):
            if energy_constrained[i] and weights[i][t] > 0.0:
                dn_cap = min(dn_cap, e_dn_i[i][t] / weights[i][t])
                up_cap = min(up_cap, e_up_i[i][t] / weights[i][t])
        e_dn_0[t] = max(0.0, dn_cap)
        e_up_0[t] = max(0.0, up_cap)

    # Check if any energy-constrained asset has weight transitions; compute exact beta in [0, 1].
    beta = 1.0
    for i in range(m):
        if not energy_constrained[i]:
            continue
        w_i = weights[i]
        has_variation = any(w_i[k] != w_i[k + 1] for k in range(n - 1))
        if not has_variation:
            continue
        run_up = 0.0
        run_dn = 0.0
        for t in range(n):
            u_it = w_i[t] * e_up_0[t] + run_up
            l_it = w_i[t] * e_dn_0[t] + run_dn
            if u_it > 1e-15:
                beta = min(beta, e_up_i[i][t] / u_it)
            if l_it > 1e-15:
                beta = min(beta, e_dn_i[i][t] / l_it)
            if t + 1 < n:
                dw = w_i[t] - w_i[t + 1]
                if dw > 0.0:
                    run_up += dw * e_up_0[t]
                    run_dn += dw * e_dn_0[t]
                elif dw < 0.0:
                    neg_dw = -dw
                    run_up += neg_dw * e_dn_0[t]
                    run_dn += neg_dw * e_up_0[t]
    beta = _clamp(beta, 0.0, 1.0)

    e_dn_in = [beta * val for val in e_dn_0]
    e_up_in = [beta * val for val in e_up_0]

    # Convert back to absolute coordinates and clamp strictly inside outer bounds.
    p_inner_min: list[float] = []
    p_inner_max: list[float] = []
    e_inner_min: list[float] = []
    e_inner_max: list[float] = []
    for t in range(n):
        p_lo = max(p_outer_min[t], min(p_center_agg[t], p_center_agg[t] - p_dn_in[t]))
        p_hi = min(p_outer_max[t], max(p_center_agg[t], p_center_agg[t] + p_up_in[t]))
        e_lo = max(e_outer_min[t], min(e_center_agg[t], e_center_agg[t] - e_dn_in[t]))
        e_hi = min(e_outer_max[t], max(e_center_agg[t], e_center_agg[t] + e_up_in[t]))
        p_inner_min.append(p_lo)
        p_inner_max.append(p_hi)
        e_inner_min.append(e_lo)
        e_inner_max.append(e_hi)

    power_vol = math.fsum(
        (p_inner_max[t] - p_inner_min[t]) * dt_hours for t in range(n)
    )
    energy_vol = math.fsum(e_inner_max[t] - e_inner_min[t] for t in range(n)) / n

    return {
        "policy": policy_name,
        "weights": weights,
        "p_inner_min": p_inner_min,
        "p_inner_max": p_inner_max,
        "e_inner_min": e_inner_min,
        "e_inner_max": e_inner_max,
        "delta_r_up": delta_r_up,
        "delta_r_dn": delta_r_dn,
        "power_vol": power_vol,
        "energy_vol": energy_vol,
    }


def _normalize_weights(raw: list[float]) -> list[float]:
    total = math.fsum(raw)
    if total <= 0.0:
        return [0.0] * len(raw)
    return [val / total for val in raw]


# ---------------------------------------------------------------------------
# Public Entrypoint 2: Minkowski Outer, Conservative Inner & Stochastic Regions
# ---------------------------------------------------------------------------


def aggregate_flexibility_regions(params: dict[str, Any]) -> dict[str, Any]:
    """Aggregate individual DER flexibility envelopes into outer, inner, and stochastic regions.

    Computes:
    1. Exact outer Minkowski sum bounds (``p_outer_min_kw``, ``p_outer_max_kw``,
       ``e_outer_min_kwh``, ``e_outer_max_kwh``).
    2. Provably disaggregatable conservative inner envelope via homothetic /
       Abel-bounded participation weights (guaranteed ``inner_subset_of_outer == True``).
    3. Chance-constrained stochastic tightening at confidence ``1 - alpha`` using
       Acklam ``probit(1 - alpha)`` and per-step / cumulative uncertainty std-devs.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be a dict")

    raw_ders = params["ders"] if "ders" in params else params.get("envelopes")
    envelopes = _ensure_envelopes(raw_ders)
    m = len(envelopes)
    n = int(envelopes[0]["horizon"])
    dt_hours = float(envelopes[0]["dt_hours"])
    asset_ids = [str(env["asset_id"]) for env in envelopes]

    # Validate alpha / confidence_level.
    has_alpha = "alpha" in params and params["alpha"] is not None
    has_conf = "confidence_level" in params and params["confidence_level"] is not None
    if has_alpha and has_conf:
        alpha = _validate_float(
            params["alpha"],
            "alpha",
            min_val=0.0,
            max_val=0.5,
            strict_min=True,
            strict_max=True,
        )
        confidence_level = _validate_float(
            params["confidence_level"],
            "confidence_level",
            min_val=0.5,
            max_val=1.0,
            strict_min=True,
            strict_max=True,
        )
        if not _is_close(confidence_level, 1.0 - alpha, scale=1.0):
            raise ValueError(
                f"Inconsistent alpha={alpha} and confidence_level={confidence_level}"
            )
    elif has_alpha:
        alpha = _validate_float(
            params["alpha"],
            "alpha",
            min_val=0.0,
            max_val=0.5,
            strict_min=True,
            strict_max=True,
        )
        confidence_level = 1.0 - alpha
    elif has_conf:
        confidence_level = _validate_float(
            params["confidence_level"],
            "confidence_level",
            min_val=0.5,
            max_val=1.0,
            strict_min=True,
            strict_max=True,
        )
        alpha = 1.0 - confidence_level
    else:
        alpha = 0.05
        confidence_level = 0.95

    z_score = probit(confidence_level)

    # Outer Minkowski sum bounds.
    p_baseline_agg = [
        math.fsum(float(envelopes[i]["p_baseline_kw"][t]) for i in range(m))
        for t in range(n)
    ]
    p_center_agg = [
        math.fsum(float(envelopes[i]["p_center_kw"][t]) for i in range(m))
        for t in range(n)
    ]
    e_center_agg = _prefix_sum(p_center_agg, dt_hours)

    p_outer_min = [
        math.fsum(float(envelopes[i]["p_min_kw"][t]) for i in range(m))
        for t in range(n)
    ]
    p_outer_max = [
        math.fsum(float(envelopes[i]["p_max_kw"][t]) for i in range(m))
        for t in range(n)
    ]
    e_outer_min = [
        math.fsum(float(envelopes[i]["e_min_kwh"][t]) for i in range(m))
        for t in range(n)
    ]
    e_outer_max = [
        math.fsum(float(envelopes[i]["e_max_kwh"][t]) for i in range(m))
        for t in range(n)
    ]

    ramp_ups = [env["ramp_up_kw_per_step"] for env in envelopes]
    ramp_downs = [env["ramp_down_kw_per_step"] for env in envelopes]
    ramp_outer_up: float | None = (
        math.fsum(float(r) for r in ramp_ups)
        if all(r is not None for r in ramp_ups)
        else None
    )
    ramp_outer_down: float | None = (
        math.fsum(float(r) for r in ramp_downs)
        if all(r is not None for r in ramp_downs)
        else None
    )

    # Per-asset inner deviation margins around p_center_i.
    p_dn_i: list[list[float]] = []
    p_up_i: list[list[float]] = []
    e_dn_i: list[list[float]] = []
    e_up_i: list[list[float]] = []
    r_dn_i: list[list[float | None]] = []
    r_up_i: list[list[float | None]] = []
    energy_constrained: list[bool] = []

    for env in envelopes:
        c_ser = [float(v) for v in env["p_center_kw"]]
        e_c_ser = _prefix_sum(c_ser, dt_hours)
        p_in_lo = [float(v) for v in env["p_inner_min_kw"]]
        p_in_hi = [float(v) for v in env["p_inner_max_kw"]]
        e_in_lo = [float(v) for v in env["e_inner_min_kwh"]]
        e_in_hi = [float(v) for v in env["e_inner_max_kwh"]]

        p_dn_i.append([max(0.0, c_ser[t] - p_in_lo[t]) for t in range(n)])
        p_up_i.append([max(0.0, p_in_hi[t] - c_ser[t]) for t in range(n)])
        e_dn_i.append([max(0.0, e_c_ser[t] - e_in_lo[t]) for t in range(n)])
        e_up_i.append([max(0.0, e_in_hi[t] - e_c_ser[t]) for t in range(n)])

        r_up = env["ramp_up_kw_per_step"]
        r_dn = env["ramp_down_kw_per_step"]
        r_up_ser: list[float | None] = [None] * n
        r_dn_ser: list[float | None] = [None] * n
        for t in range(1, n):
            dc = c_ser[t] - c_ser[t - 1]
            if r_up is not None:
                r_up_ser[t] = max(0.0, float(r_up) - dc)
            if r_dn is not None:
                r_dn_ser[t] = max(0.0, float(r_dn) + dc)
        r_up_i.append(r_up_ser)
        r_dn_i.append(r_dn_ser)
        energy_constrained.append(bool(env["physics"].get("energy_constrained", True)))

    # Generate candidate weight schedules and pick the highest-volume guaranteed-feasible inner polytope.
    candidates: list[tuple[str, list[list[float]]]] = []

    # Candidate A: Constant power-proportional weights across all assets.
    avg_p_cap = [
        math.fsum(p_dn_i[i][t] + p_up_i[i][t] for t in range(n)) / n for i in range(m)
    ]
    w_const_p = _normalize_weights(avg_p_cap)
    candidates.append(
        ("constant_power_weighted", [[w_const_p[i]] * n for i in range(m)])
    )

    # Candidate B: Constant energy-proportional weights across all assets.
    avg_e_cap = [
        math.fsum(e_dn_i[i][t] + e_up_i[i][t] for t in range(n)) / n for i in range(m)
    ]
    w_const_e = _normalize_weights(avg_e_cap)
    candidates.append(
        ("constant_energy_weighted", [[w_const_e[i]] * n for i in range(m)])
    )

    # Candidate C: Constant geometric-mean sqrt(P * E) weights (balanced C-rate mix).
    geom_cap = [math.sqrt(max(0.0, avg_p_cap[i] * avg_e_cap[i])) for i in range(m)]
    w_const_g = _normalize_weights(geom_cap)
    candidates.append(
        ("constant_balanced_weighted", [[w_const_g[i]] * n for i in range(m)])
    )

    # Candidate D: Constant weights over always-active subset (avoids 365-day switching loss on long horizons).
    always_active_p = [
        avg_p_cap[i]
        if all((p_dn_i[i][t] + p_up_i[i][t]) > 1e-12 for t in range(n))
        else 0.0
        for i in range(m)
    ]
    if math.fsum(always_active_p) > 0.0 and any(v == 0.0 for v in always_active_p):
        w_always = _normalize_weights(always_active_p)
        candidates.append(
            ("constant_always_active", [[w_always[i]] * n for i in range(m)])
        )

    # Candidate E: Time-varying active-set power-proportional weights (captures disjoint EV/PV windows).
    w_tv: list[list[float]] = [[0.0] * n for _ in range(m)]
    for t in range(n):
        step_caps = [p_dn_i[i][t] + p_up_i[i][t] for i in range(m)]
        step_w = _normalize_weights(step_caps)
        for i in range(m):
            w_tv[i][t] = step_w[i]
    candidates.append(("time_varying_active_set", w_tv))

    outer_power_vol = math.fsum(
        (p_outer_max[t] - p_outer_min[t]) * dt_hours for t in range(n)
    )
    outer_energy_vol = math.fsum(e_outer_max[t] - e_outer_min[t] for t in range(n)) / n

    best_eval: dict[str, Any] | None = None
    best_score = (-1.0, -1.0)
    for cname, cweights in candidates:
        res = _evaluate_inner_policy(
            policy_name=cname,
            weights=cweights,
            envelopes=envelopes,
            p_center_agg=p_center_agg,
            e_center_agg=e_center_agg,
            p_outer_min=p_outer_min,
            p_outer_max=p_outer_max,
            e_outer_min=e_outer_min,
            e_outer_max=e_outer_max,
            p_dn_i=p_dn_i,
            p_up_i=p_up_i,
            e_dn_i=e_dn_i,
            e_up_i=e_up_i,
            r_dn_i=r_dn_i,
            r_up_i=r_up_i,
            energy_constrained=energy_constrained,
            dt_hours=dt_hours,
        )
        p_ratio = res["power_vol"] / outer_power_vol if outer_power_vol > 0.0 else 1.0
        e_ratio = (
            res["energy_vol"] / outer_energy_vol if outer_energy_vol > 0.0 else 1.0
        )
        # Prefer candidates with strong joint power & energy capture (geometric score).
        joint = math.sqrt(max(0.0, p_ratio * e_ratio))
        score = (joint, p_ratio + e_ratio)
        if best_eval is None or score > best_score:
            best_eval = res
            best_score = score

    assert best_eval is not None
    p_inner_min: list[float] = best_eval["p_inner_min"]
    p_inner_max: list[float] = best_eval["p_inner_max"]
    e_inner_min: list[float] = best_eval["e_inner_min"]
    e_inner_max: list[float] = best_eval["e_inner_max"]
    delta_r_up: list[float | None] = best_eval["delta_r_up"]
    delta_r_dn: list[float | None] = best_eval["delta_r_dn"]
    allocation_weights: list[list[float]] = best_eval["weights"]
    allocation_policy: str = best_eval["policy"]

    # Scalar summary inner ramp limits (minimum over steps t >= 1 if constrained).
    finite_r_up = [r for r in delta_r_up[1:] if r is not None]
    finite_r_dn = [r for r in delta_r_dn[1:] if r is not None]
    ramp_inner_up: float | None = min(finite_r_up) if finite_r_up else None
    ramp_inner_down: float | None = min(finite_r_dn) if finite_r_dn else None

    # Verify inner_subset_of_outer invariant across every step.
    inner_subset_of_outer = True
    for t in range(n):
        p_scale = max(1.0, abs(p_outer_min[t]), abs(p_outer_max[t]))
        e_scale = max(1.0, abs(e_outer_min[t]), abs(e_outer_max[t]))
        if not (
            p_outer_min[t] - _tol(p_scale)
            <= p_inner_min[t]
            <= p_inner_max[t] + _tol(p_scale)
            and p_inner_max[t] <= p_outer_max[t] + _tol(p_scale)
            and e_outer_min[t] - _tol(e_scale)
            <= e_inner_min[t]
            <= e_inner_max[t] + _tol(e_scale)
            and e_inner_max[t] <= e_outer_max[t] + _tol(e_scale)
        ):
            inner_subset_of_outer = False
            break

    inner_power_vol = math.fsum(
        (p_inner_max[t] - p_inner_min[t]) * dt_hours for t in range(n)
    )
    inner_energy_vol = math.fsum(e_inner_max[t] - e_inner_min[t] for t in range(n)) / n
    inner_to_outer_power_ratio = (
        _clamp(inner_power_vol / outer_power_vol, 0.0, 1.0)
        if outer_power_vol > 0.0
        else 1.0
    )
    inner_to_outer_energy_ratio = (
        _clamp(inner_energy_vol / outer_energy_vol, 0.0, 1.0)
        if outer_energy_vol > 0.0
        else 1.0
    )

    # Effective aggregate per-step uncertainty sigma_kw (RSS of aggregate + per-asset sigmas).
    agg_sigma_input = _validate_sigma_series(params.get("sigma_kw"), "sigma_kw", n)
    sigma_agg: list[float] = []
    for t in range(n):
        sq_terms = [agg_sigma_input[t] * agg_sigma_input[t]]
        for env in envelopes:
            s_i = float(env["sigma_kw"][t])
            sq_terms.append(s_i * s_i)
        sigma_agg.append(math.sqrt(math.fsum(sq_terms)))

    # Cumulative energy uncertainty sigma_e_kwh.
    raw_sigma_e = params.get("sigma_e_kwh")
    if raw_sigma_e is not None:
        sigma_e_kwh = _validate_float_series(
            raw_sigma_e, "sigma_e_kwh", expected_len=n, min_val=0.0
        )
    else:
        cum_var = _prefix_sum([s * s for s in sigma_agg])
        sigma_e_kwh = [dt_hours * math.sqrt(max(0.0, v)) for v in cum_var]

    # Chance-constrained stochastic tightening of inner conservative envelope.
    p_stoch_min: list[float] = []
    p_stoch_max: list[float] = []
    e_stoch_min: list[float] = []
    e_stoch_max: list[float] = []
    stochastic_feasible = True
    for t in range(n):
        ps_lo = p_inner_min[t] + z_score * sigma_agg[t]
        ps_hi = p_inner_max[t] - z_score * sigma_agg[t]
        es_lo = e_inner_min[t] + z_score * sigma_e_kwh[t]
        es_hi = e_inner_max[t] - z_score * sigma_e_kwh[t]

        p_scale = max(1.0, abs(p_inner_min[t]), abs(p_inner_max[t]))
        e_scale = max(1.0, abs(e_inner_min[t]), abs(e_inner_max[t]))
        if ps_lo > ps_hi + _tol(p_scale) or es_lo > es_hi + _tol(e_scale):
            stochastic_feasible = False
        else:
            if ps_lo > ps_hi:
                mid = 0.5 * (ps_lo + ps_hi)
                ps_lo = mid
                ps_hi = mid
            if es_lo > es_hi:
                mid = 0.5 * (es_lo + es_hi)
                es_lo = mid
                es_hi = mid

        p_stoch_min.append(ps_lo)
        p_stoch_max.append(ps_hi)
        e_stoch_min.append(es_lo)
        e_stoch_max.append(es_hi)

    if stochastic_feasible:
        stoch_power_vol = math.fsum(
            max(0.0, p_stoch_max[t] - p_stoch_min[t]) * dt_hours for t in range(n)
        )
        stoch_energy_vol = (
            math.fsum(max(0.0, e_stoch_max[t] - e_stoch_min[t]) for t in range(n)) / n
        )
        stoch_to_inner_p = (
            _clamp(stoch_power_vol / inner_power_vol, 0.0, 1.0)
            if inner_power_vol > 0.0
            else 1.0
        )
        stoch_to_inner_e = (
            _clamp(stoch_energy_vol / inner_energy_vol, 0.0, 1.0)
            if inner_energy_vol > 0.0
            else 1.0
        )
    else:
        stoch_power_vol = 0.0
        stoch_energy_vol = 0.0
        stoch_to_inner_p = 0.0
        stoch_to_inner_e = 0.0

    return {
        "sign_convention": SIGN_CONVENTION,
        "horizon": n,
        "dt_hours": dt_hours,
        "n_ders": m,
        "asset_ids": asset_ids,
        "p_baseline_kw": p_baseline_agg,
        "p_center_kw": p_center_agg,
        "p_outer_min_kw": p_outer_min,
        "p_outer_max_kw": p_outer_max,
        "e_outer_min_kwh": e_outer_min,
        "e_outer_max_kwh": e_outer_max,
        "ramp_outer_up_kw_per_step": ramp_outer_up,
        "ramp_outer_down_kw_per_step": ramp_outer_down,
        "outer_flex_volume_kwh": outer_power_vol,
        "p_inner_min_kw": p_inner_min,
        "p_inner_max_kw": p_inner_max,
        "e_inner_min_kwh": e_inner_min,
        "e_inner_max_kwh": e_inner_max,
        "ramp_inner_up_kw_per_step": ramp_inner_up,
        "ramp_inner_down_kw_per_step": ramp_inner_down,
        "delta_ramp_inner_up_kw": delta_r_up,
        "delta_ramp_inner_down_kw": delta_r_dn,
        "inner_flex_volume_kwh": inner_power_vol,
        "inner_subset_of_outer": inner_subset_of_outer,
        "inner_to_outer_power_ratio": inner_to_outer_power_ratio,
        "inner_to_outer_energy_ratio": inner_to_outer_energy_ratio,
        "allocation_policy": allocation_policy,
        "allocation_weights": allocation_weights,
        "alpha": alpha,
        "confidence_level": confidence_level,
        "z_score": z_score,
        "sigma_kw": sigma_agg,
        "sigma_e_kwh": sigma_e_kwh,
        "p_stoch_min_kw": p_stoch_min,
        "p_stoch_max_kw": p_stoch_max,
        "e_stoch_min_kwh": e_stoch_min,
        "e_stoch_max_kwh": e_stoch_max,
        "stochastic_flex_volume_kwh": stoch_power_vol,
        "stochastic_feasible": stochastic_feasible,
        "stochastic_subset_of_inner": stochastic_feasible,
        "stochastic_to_inner_power_ratio": stoch_to_inner_p,
        "stochastic_to_inner_energy_ratio": stoch_to_inner_e,
        "der_envelopes": envelopes,
    }


# ---------------------------------------------------------------------------
# Independent Physical Audit & Disaggregation Helpers
# ---------------------------------------------------------------------------


def _audit_asset_dispatch(
    env: dict[str, Any],
    p_series: list[float],
) -> tuple[list[float], dict[str, float]]:
    """Independently simulate true asset physics and measure exact constraint violations."""
    n = int(env["horizon"])
    dt_hours = float(env["dt_hours"])
    p_min = env["p_min_kw"]
    p_max = env["p_max_kw"]
    ramp_up = env["ramp_up_kw_per_step"]
    ramp_down = env["ramp_down_kw_per_step"]
    p_initial = env["p_initial_kw"]
    physics = env["physics"]
    kind = str(physics["kind"])

    max_p_viol = 0.0
    max_e_viol = 0.0
    max_r_viol = 0.0

    prev = p_initial
    for t in range(n):
        p_val = p_series[t]
        p_scale = max(1.0, abs(float(p_min[t])), abs(float(p_max[t])), abs(p_val))
        p_tol = _tol(p_scale)
        if p_val < float(p_min[t]) - p_tol:
            max_p_viol = max(max_p_viol, float(p_min[t]) - p_val)
        elif p_val > float(p_max[t]) + p_tol:
            max_p_viol = max(max_p_viol, p_val - float(p_max[t]))

        if prev is not None:
            diff = p_val - prev
            if ramp_up is not None:
                r_tol = _tol(max(p_scale, float(ramp_up)))
                if diff > float(ramp_up) + r_tol:
                    max_r_viol = max(max_r_viol, diff - float(ramp_up))
            if ramp_down is not None:
                r_tol = _tol(max(p_scale, float(ramp_down)))
                if -diff > float(ramp_down) + r_tol:
                    max_r_viol = max(max_r_viol, (-diff) - float(ramp_down))
        prev = p_val

    if kind == "storage":
        soc_min = float(physics["soc_min_kwh"])
        soc_max = float(physics["soc_max_kwh"])
        soc_init = float(physics["soc_initial_kwh"])
        soc_f_min = float(physics["soc_final_min_kwh"])
        soc_f_max = float(physics["soc_final_max_kwh"])
        eta_c = float(physics["eta_charge"])
        eta_d = float(physics["eta_discharge"])
        soc_scale = max(1.0, abs(soc_max), abs(soc_min))
        s_tol = _tol(soc_scale)

        states: list[float] = [soc_init]
        soc = soc_init
        for t in range(n):
            soc += _storage_delta_soc(p_series[t], dt_hours, eta_c, eta_d)
            states.append(soc)
            if soc < soc_min - s_tol:
                max_e_viol = max(max_e_viol, soc_min - soc)
            elif soc > soc_max + s_tol:
                max_e_viol = max(max_e_viol, soc - soc_max)
        if soc < soc_f_min - s_tol:
            max_e_viol = max(max_e_viol, soc_f_min - soc)
        elif soc > soc_f_max + s_tol:
            max_e_viol = max(max_e_viol, soc - soc_f_max)

        return states, {
            "max_power_violation_kw": max_p_viol,
            "max_energy_violation_kwh": max_e_viol,
            "max_ramp_violation_kw": max_r_viol,
        }

    if kind == "thermal_rc":
        a_decay = float(physics["a_decay"])
        b_gain = float(physics["b_gain"])
        c_th = float(physics["thermal_capacitance_kwh_per_c"])
        outdoor = physics["outdoor_temp_c"]
        t_min = float(physics["t_min_c"])
        t_max = float(physics["t_max_c"])
        t_init = float(physics["t_initial_c"])
        temp_scale = max(1.0, abs(t_max), abs(t_min), abs(t_init))
        t_tol = _tol(temp_scale)

        states = [t_init]
        t_cur = t_init
        for t in range(n):
            t_cur = (
                a_decay * t_cur
                + (1.0 - a_decay) * float(outdoor[t])
                + b_gain * p_series[t]
            )
            states.append(t_cur)
            if t_cur < t_min - t_tol:
                # Report thermal comfort excursion in equivalent thermal energy kWh (C * dT).
                max_e_viol = max(max_e_viol, (t_min - t_cur) * c_th)
            elif t_cur > t_max + t_tol:
                max_e_viol = max(max_e_viol, (t_cur - t_max) * c_th)

        return states, {
            "max_power_violation_kw": max_p_viol,
            "max_energy_violation_kwh": max_e_viol,
            "max_ramp_violation_kw": max_r_viol,
        }

    # CURTAILABLE_PV: cumulative electrical energy state.
    states = _prefix_sum(p_series, dt_hours)
    return states, {
        "max_power_violation_kw": max_p_viol,
        "max_energy_violation_kwh": 0.0,
        "max_ramp_violation_kw": max_r_viol,
    }


def _feasible_projection_disaggregate(
    envelopes: list[dict[str, Any]],
    p_agg_target: list[float],
) -> list[list[float]]:
    """Step-by-step exact-physics feasible projection and proportional slack allocation."""
    m = len(envelopes)
    n = len(p_agg_target)
    dt_hours = float(envelopes[0]["dt_hours"])

    dispatches: list[list[float]] = [[0.0] * n for _ in range(m)]
    states_cur: list[float] = []
    prev_p: list[float | None] = []
    for env in envelopes:
        phys = env["physics"]
        kind = str(phys["kind"])
        if kind == "storage":
            states_cur.append(float(phys["soc_initial_kwh"]))
        elif kind == "thermal_rc":
            states_cur.append(float(phys["t_initial_c"]))
        else:
            states_cur.append(0.0)
        prev_p.append(env["p_initial_kw"])

    for t in range(n):
        lo_step: list[float] = [0.0] * m
        hi_step: list[float] = [0.0] * m
        ref_step: list[float] = [0.0] * m

        for i, env in enumerate(envelopes):
            lo_i = float(env["p_min_kw"][t])
            hi_i = float(env["p_max_kw"][t])
            r_dn = env["ramp_down_kw_per_step"]
            r_up = env["ramp_up_kw_per_step"]
            prev_val = prev_p[i]
            if prev_val is not None:
                if r_dn is not None:
                    lo_i = max(lo_i, prev_val - float(r_dn))
                if r_up is not None:
                    hi_i = min(hi_i, prev_val + float(r_up))

            phys = env["physics"]
            kind = str(phys["kind"])
            if kind == "storage":
                s_min_next = float(phys["state_min"][t + 1])
                s_max_next = float(phys["state_max"][t + 1])
                eta_c = float(phys["eta_charge"])
                eta_d = float(phys["eta_discharge"])
                p_need_lo = _storage_inv_delta_soc(
                    s_min_next - states_cur[i], dt_hours, eta_c, eta_d
                )
                p_need_hi = _storage_inv_delta_soc(
                    s_max_next - states_cur[i], dt_hours, eta_c, eta_d
                )
                lo_i = max(lo_i, p_need_lo)
                hi_i = min(hi_i, p_need_hi)
                if lo_i <= hi_i and (r_up is not None or r_dn is not None):
                    lo_i, hi_i = _storage_ramp_continuation_bounds(
                        t=t,
                        soc_cur=states_cur[i],
                        lo_init=lo_i,
                        hi_init=hi_i,
                        p_min=env["p_min_kw"],
                        p_max=env["p_max_kw"],
                        state_min=phys["state_min"],
                        state_max=phys["state_max"],
                        soc_min=float(phys["soc_min_kwh"]),
                        soc_max=float(phys["soc_max_kwh"]),
                        dt_hours=dt_hours,
                        eta_charge=eta_c,
                        eta_discharge=eta_d,
                        ramp_up=float(r_up) if r_up is not None else None,
                        ramp_down=float(r_dn) if r_dn is not None else None,
                    )
            elif kind == "thermal_rc":
                t_min_next = float(phys["state_min"][t + 1])
                t_max_next = float(phys["state_max"][t + 1])
                a_decay = float(phys["a_decay"])
                b_gain = float(phys["b_gain"])
                t_out = float(phys["outdoor_temp_c"][t])
                p_need_lo = (
                    t_min_next - a_decay * states_cur[i] - (1.0 - a_decay) * t_out
                ) / b_gain
                p_need_hi = (
                    t_max_next - a_decay * states_cur[i] - (1.0 - a_decay) * t_out
                ) / b_gain
                lo_i = max(lo_i, p_need_lo)
                hi_i = min(hi_i, p_need_hi)
                if lo_i <= hi_i and (r_up is not None or r_dn is not None):
                    lo_i, hi_i = _thermal_ramp_continuation_bounds(
                        t=t,
                        t_cur=states_cur[i],
                        lo_init=lo_i,
                        hi_init=hi_i,
                        p_min=env["p_min_kw"],
                        p_max=env["p_max_kw"],
                        state_min=phys["state_min"],
                        state_max=phys["state_max"],
                        t_min_c=float(phys["t_min_c"]),
                        t_max_c=float(phys["t_max_c"]),
                        a_decay=a_decay,
                        b_gain=b_gain,
                        outdoor_temp_c=phys["outdoor_temp_c"],
                        ramp_up=float(r_up) if r_up is not None else None,
                        ramp_down=float(r_dn) if r_dn is not None else None,
                    )

            if lo_i > hi_i:
                mid = 0.5 * (lo_i + hi_i)
                lo_i = mid
                hi_i = mid

            lo_step[i] = lo_i
            hi_step[i] = hi_i
            ref_step[i] = _clamp(float(env["p_center_kw"][t]), lo_i, hi_i)

        agg_lo = math.fsum(lo_step)
        agg_hi = math.fsum(hi_step)
        target_ach = _clamp(p_agg_target[t], agg_lo, agg_hi)
        ref_sum = math.fsum(ref_step)
        delta = target_ach - ref_sum

        chosen = list(ref_step)
        if delta > 0.0:
            slacks = [hi_step[i] - ref_step[i] for i in range(m)]
            total_slack = math.fsum(slacks)
            if total_slack > 0.0:
                ratio = delta / total_slack
                for i in range(m):
                    chosen[i] = _clamp(
                        ref_step[i] + ratio * slacks[i], lo_step[i], hi_step[i]
                    )
        elif delta < 0.0:
            slacks = [ref_step[i] - lo_step[i] for i in range(m)]
            total_slack = math.fsum(slacks)
            if total_slack > 0.0:
                ratio = (-delta) / total_slack
                for i in range(m):
                    chosen[i] = _clamp(
                        ref_step[i] - ratio * slacks[i], lo_step[i], hi_step[i]
                    )

        for i, env in enumerate(envelopes):
            p_val = chosen[i]
            dispatches[i][t] = p_val
            prev_p[i] = p_val
            phys = env["physics"]
            kind = str(phys["kind"])
            if kind == "storage":
                states_cur[i] += _storage_delta_soc(
                    p_val,
                    dt_hours,
                    float(phys["eta_charge"]),
                    float(phys["eta_discharge"]),
                )
            elif kind == "thermal_rc":
                a_decay = float(phys["a_decay"])
                b_gain = float(phys["b_gain"])
                t_out = float(phys["outdoor_temp_c"][t])
                states_cur[i] = (
                    a_decay * states_cur[i] + (1.0 - a_decay) * t_out + b_gain * p_val
                )

    return dispatches


def _blend_to_feasible_dispatch(
    env: dict[str, Any],
    raw_p: list[float],
) -> tuple[list[float], list[float], dict[str, float]]:
    """Convexly blend an infeasible per-asset trajectory toward guaranteed-feasible ``p_center``."""
    c_i = [float(v) for v in env["p_center_kw"]]
    n = len(c_i)
    lam_lo = 0.0
    lam_hi = 1.0
    best_p = list(c_i)
    best_st, best_viol = _audit_asset_dispatch(env, best_p)
    for _ in range(32):
        lam_mid = 0.5 * (lam_lo + lam_hi)
        cand_p = [(1.0 - lam_mid) * c_i[k] + lam_mid * raw_p[k] for k in range(n)]
        c_st, c_viol = _audit_asset_dispatch(env, cand_p)
        if (
            c_viol["max_power_violation_kw"] == 0.0
            and c_viol["max_energy_violation_kwh"] == 0.0
            and c_viol["max_ramp_violation_kw"] == 0.0
        ):
            lam_lo = lam_mid
            best_p, best_st, best_viol = cand_p, c_st, c_viol
        else:
            lam_hi = lam_mid
    return best_p, best_st, best_viol


# ---------------------------------------------------------------------------
# Public Entrypoint 3: Feasibility-Preserving Disaggregation
# ---------------------------------------------------------------------------


def disaggregate_flexibility_dispatch(params: dict[str, Any]) -> dict[str, Any]:
    """Disaggregate an aggregate power trajectory across individual DERs.

    First attempts exact homothetic allocation using the conservative inner
    envelope's participation weights; if any asset would violate a physical
    constraint (e.g., when ``p_agg_kw`` lies outside the conservative inner
    envelope), falls back seamlessly to exact-physics feasible projection with
    proportional slack allocation. Never silently violates any DER's physical
    bounds.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be a dict")

    if "region" in params and params["region"] is not None:
        region = params["region"]
        if not isinstance(region, dict) or "der_envelopes" not in region:
            raise ValueError(
                "region must be a dict returned by aggregate_flexibility_regions"
            )
    else:
        raw_ders = params["ders"] if "ders" in params else params.get("envelopes")
        region = aggregate_flexibility_regions({"ders": raw_ders})

    envelopes: list[dict[str, Any]] = region["der_envelopes"]
    m = len(envelopes)
    n = int(region["horizon"])
    dt_hours = float(region["dt_hours"])
    p_agg_target = _validate_float_series(
        params.get("p_agg_kw"), "p_agg_kw", expected_len=n
    )

    p_center_agg: list[float] = region["p_center_kw"]
    weights: list[list[float]] = region["allocation_weights"]

    # Stage 1: Exact homothetic candidate (guaranteed feasible for any target in inner envelope).
    hom_candidate: list[list[float]] = [[0.0] * n for _ in range(m)]
    for t in range(n):
        dp = p_agg_target[t] - float(p_center_agg[t])
        for i in range(m):
            hom_candidate[i][t] = (
                float(envelopes[i]["p_center_kw"][t]) + float(weights[i][t]) * dp
            )

    hom_states: list[list[float]] = []
    hom_viols: list[dict[str, float]] = []
    hom_feasible = True
    for i in range(m):
        st, viol = _audit_asset_dispatch(envelopes[i], hom_candidate[i])
        hom_states.append(st)
        hom_viols.append(viol)
        if (
            viol["max_power_violation_kw"] > 0.0
            or viol["max_energy_violation_kwh"] > 0.0
            or viol["max_ramp_violation_kw"] > 0.0
        ):
            hom_feasible = False

    hom_reconciled = hom_feasible
    if hom_reconciled:
        for t in range(n):
            ach_t = math.fsum(hom_candidate[i][t] for i in range(m))
            scale_t = max(
                1.0,
                abs(p_agg_target[t]),
                abs(float(region["p_outer_min_kw"][t])),
                abs(float(region["p_outer_max_kw"][t])),
            )
            if not _is_close(ach_t, p_agg_target[t], scale=scale_t):
                hom_reconciled = False
                break

    if hom_feasible and hom_reconciled:
        chosen_dispatches = hom_candidate
        chosen_states = hom_states
        chosen_viols = hom_viols
        method_used = "homothetic_exact"
    else:
        # Stage 2: Exact-physics feasible projection + proportional slack allocation.
        chosen_dispatches = _feasible_projection_disaggregate(envelopes, p_agg_target)
        chosen_states = []
        chosen_viols = []
        for i in range(m):
            st, viol = _audit_asset_dispatch(envelopes[i], chosen_dispatches[i])
            if (
                viol["max_power_violation_kw"] > 0.0
                or viol["max_energy_violation_kwh"] > 0.0
                or viol["max_ramp_violation_kw"] > 0.0
            ):
                chosen_dispatches[i], st, viol = _blend_to_feasible_dispatch(
                    envelopes[i], chosen_dispatches[i]
                )
            chosen_states.append(st)
            chosen_viols.append(viol)
        method_used = "feasible_projection"

    p_agg_achieved = [
        math.fsum(chosen_dispatches[i][t] for i in range(m)) for t in range(n)
    ]
    tracking_error_kw = [p_agg_achieved[t] - p_agg_target[t] for t in range(n)]
    max_tracking_error_kw = max((abs(err) for err in tracking_error_kw), default=0.0)
    unserved_flex_kwh = math.fsum(abs(err) * dt_hours for err in tracking_error_kw)

    max_p_viol = max((v["max_power_violation_kw"] for v in chosen_viols), default=0.0)
    max_e_viol = max((v["max_energy_violation_kwh"] for v in chosen_viols), default=0.0)
    max_r_viol = max((v["max_ramp_violation_kw"] for v in chosen_viols), default=0.0)
    max_constraint_violation = max(max_p_viol, max_e_viol, max_r_viol)
    all_assets_feasible = max_constraint_violation == 0.0

    reconciled_steps = True
    for t in range(n):
        scale_t = max(
            1.0,
            abs(p_agg_target[t]),
            abs(float(region["p_outer_min_kw"][t])),
            abs(float(region["p_outer_max_kw"][t])),
        )
        if not _is_close(p_agg_achieved[t], p_agg_target[t], scale=scale_t):
            reconciled_steps = False
            break
    disaggregation_reconciled = all_assets_feasible and reconciled_steps

    dispatches_map: dict[str, list[float]] = {}
    states_map: dict[str, list[float]] = {}
    viols_map: dict[str, dict[str, float]] = {}
    for i, env in enumerate(envelopes):
        aid = str(env["asset_id"])
        dispatches_map[aid] = chosen_dispatches[i]
        states_map[aid] = chosen_states[i]
        viols_map[aid] = chosen_viols[i]

    return {
        "sign_convention": SIGN_CONVENTION,
        "horizon": n,
        "dt_hours": dt_hours,
        "p_agg_target_kw": p_agg_target,
        "p_agg_achieved_kw": p_agg_achieved,
        "dispatches": dispatches_map,
        "asset_states": states_map,
        "asset_violations": viols_map,
        "tracking_error_kw": tracking_error_kw,
        "max_tracking_error_kw": max_tracking_error_kw,
        "unserved_flex_kwh": unserved_flex_kwh,
        "max_power_violation_kw": max_p_viol,
        "max_energy_violation_kwh": max_e_viol,
        "max_ramp_violation_kw": max_r_viol,
        "max_constraint_violation": max_constraint_violation,
        "all_assets_feasible": all_assets_feasible,
        "disaggregation_reconciled": disaggregation_reconciled,
        "method_used": method_used,
    }


# ---------------------------------------------------------------------------
# Public Entrypoint 4: End-to-End Portfolio Flexibility Evaluation
# ---------------------------------------------------------------------------


def evaluate_flexibility_portfolio(params: dict[str, Any]) -> dict[str, Any]:
    """Run full KER4/T3.3 portfolio aggregation and dispatch disaggregation.

    Aggregates all DERs into outer, conservative inner, and chance-constrained
    stochastic flexibility regions, then disaggregates either the supplied
    ``p_agg_kw`` target or the aggregate baseline trajectory and reports summary
    KPIs and feasibility certificates.
    """
    if not isinstance(params, dict):
        raise ValueError("params must be a dict")

    agg_params: dict[str, Any] = {}
    if "ders" in params:
        agg_params["ders"] = params["ders"]
    elif "envelopes" in params:
        agg_params["envelopes"] = params["envelopes"]
    for key in ("alpha", "confidence_level", "sigma_kw", "sigma_e_kwh"):
        if key in params and params[key] is not None:
            agg_params[key] = params[key]

    region = aggregate_flexibility_regions(agg_params)
    p_agg_target = (
        params["p_agg_kw"]
        if "p_agg_kw" in params and params["p_agg_kw"] is not None
        else region["p_baseline_kw"]
    )
    disaggregation = disaggregate_flexibility_dispatch(
        {"region": region, "p_agg_kw": p_agg_target}
    )

    summary = {
        "outer_flex_volume_kwh": region["outer_flex_volume_kwh"],
        "inner_flex_volume_kwh": region["inner_flex_volume_kwh"],
        "stochastic_flex_volume_kwh": region["stochastic_flex_volume_kwh"],
        "inner_to_outer_power_ratio": region["inner_to_outer_power_ratio"],
        "inner_to_outer_energy_ratio": region["inner_to_outer_energy_ratio"],
        "inner_subset_of_outer": region["inner_subset_of_outer"],
        "stochastic_feasible": region["stochastic_feasible"],
        "all_assets_feasible": disaggregation["all_assets_feasible"],
        "disaggregation_reconciled": disaggregation["disaggregation_reconciled"],
        "max_constraint_violation": disaggregation["max_constraint_violation"],
        "unserved_flex_kwh": disaggregation["unserved_flex_kwh"],
    }

    return {
        "sign_convention": SIGN_CONVENTION,
        "horizon": region["horizon"],
        "dt_hours": region["dt_hours"],
        "n_ders": region["n_ders"],
        "region": region,
        "disaggregation": disaggregation,
        "summary": summary,
    }
