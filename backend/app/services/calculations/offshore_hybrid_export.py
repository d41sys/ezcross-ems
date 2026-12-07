"""Offshore Wind, Floating Solar, Subsea HVDC/HVAC Export & Electrolysis Dispatch Engine.

Pure stdlib-only physics and exact convex optimization module for North Sea energy
islands and hybrid offshore renewable parks co-locating offshore wind farms, floating
solar PV (FPV) arrays, subsea HVAC or HVDC-VSC export cables, battery energy storage
systems (BESS), and offshore/onshore PEM electrolysis with hydrogen buffer storage.

Core capabilities:
1. Offshore Hybrid Generation Physics (`compute_offshore_hybrid_generation`):
   - IEC 61400-12-1 air-density-adjusted cubic wind power curve (cut-in, cubic ramp,
     rated plateau, storm cut-out), array wake-loss, collection efficiency, and
     availability.
   - Marine floating PV model with water-coupled Faiman cell temperature cooling,
     wave-height tilt mismatch derating, marine surface albedo boost, salt-soiling
     loss, and inverter AC clipping, plus quantified water-cooling energy gain and
     exact wind-PV Pearson correlation telemetry.
2. Subsea Export Cable Physics (`evaluate_subsea_export_cable`):
   - IEC 60287 seabed ambient temperature thermal ampacity derating.
   - HVAC subsea cable: shunt charging reactive current I_c = omega * C * V_ph * L
     (with configurable reactive compensation), active ampacity derating
     sqrt(max(0, I_max^2 - I_c^2)), distributed charging ohmic loss, and quadratic
     I^2 * R active ohmic loss.
   - HVDC-VSC subsea cable: bipolar VSC converter station three-term polynomial losses
     (no-load + linear + quadratic per station) and DC cable I^2 * R ohmic loss with
     zero reactive charging penalty.
   - Exact concave piecewise-linear (PWL) discretization of net variable delivered
     power for exact LP co-optimization alongside continuous-vs-PWL diagnostic error.
3. Exact Hybrid Power-vs-Hydrogen + BESS Co-Optimization
   (`optimize_offshore_hybrid_dispatch`) & H2 Buffer Dispatch
   (`optimize_h2_buffer_dispatch`):
   - Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with
     affine scale/shift renormalization, exact gamma == 0 horizon splitting, and KKT
     dual-to-primal backtracking).
   - Supports both offshore electrolysis (competing directly with the subsea cable on
     the offshore bus) and onshore electrolysis (sharing subsea cable capacity while
     monetizing negative onshore spot prices), multi-band electrolyser efficiency,
     asymmetric storage efficiencies, self-discharge, degradation costs, variable
     timestep durations (15-min MTU / hourly), negative spot prices, and terminal
     inventory bounds.
4. Baseline-Delta KPIs & Project Economics (`evaluate_offshore_hybrid_park`):
   - Apples-to-apples wind-only direct export baseline evaluated on the identical PWL
     subsea cable loss model, guaranteeing strict baseline feasibility dominance
     (hybrid_net_revenue >= baseline_net_revenue) on shared feasible bounds and exact
     < 1e-9 EUR accounting parity between dispatch and economics.
   - Avoided curtailment (MWh, %), subsea cable load-factor uplift, H2 output (t/yr)
     & LCOH breakdown, avoided CO2 (tCO2e), and discounted incremental NPV gain (EUR).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Physical & Regulatory Constants
# ---------------------------------------------------------------------------

STANDARD_AIR_DENSITY_KG_M3: float = 1.225
STC_IRRADIANCE_W_M2: float = 1_000.0
STC_CELL_TEMP_C: float = 25.0
SQRT_3: float = math.sqrt(3.0)
TWO_PI: float = 2.0 * math.pi
HOURS_PER_YEAR: float = 8_760.0

# Hydrogen physical & EU RFNBO regulatory constants
H2_LHV_KWH_PER_KG: float = 33.33
H2_HHV_KWH_PER_KG: float = 39.41
# EU RFNBO fossil comparator: 94 g CO2e/MJ * 120 MJ/kg H2 LHV = 11.28 kg CO2e/kg H2
RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2: float = 11.28

# Default marine & cable reference parameters
DEFAULT_SEABED_REF_TEMP_C: float = 15.0
DEFAULT_CABLE_MAX_TEMP_C: float = 90.0
DEFAULT_HVAC_FREQ_HZ: float = 50.0
DEFAULT_EXPORT_PWL_SEGMENTS: int = 8

# Numerical tolerances & Slope Trick renormalization thresholds
_RENORM_SCALE_MIN: float = 1e-6
_RENORM_SCALE_MAX: float = 1e6
_EPS_WIDTH: float = 1e-12
_EPS_FEAS: float = 1e-7
_EPS_ZERO: float = 1e-12

_VALID_CABLE_TECHS: frozenset[str] = frozenset({"hvac", "hvdc_vsc"})
_VALID_EL_LOCATIONS: frozenset[str] = frozenset({"offshore", "onshore"})


# ---------------------------------------------------------------------------
# Strict Input Validation Helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    """Validate that value is a Mapping."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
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
    """Validate finite real number, rejecting bool, NaN, and ±Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min:
            if val <= min_value:
                raise ValueError(f"{name} must be > {min_value}, got {val}")
        elif val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
    if max_value is not None:
        if strict_max:
            if val >= max_value:
                raise ValueError(f"{name} must be < {max_value}, got {val}")
        elif val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}")
    return val


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Validate integer within optional bounds (rejecting bool and float)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate strict boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_str_choice(value: Any, name: str, choices: frozenset[str]) -> str:
    """Validate string membership in allowed choices."""
    if not isinstance(value, str) or value not in choices:
        allowed = ", ".join(sorted(choices))
        raise ValueError(f"{name} must be one of {{{allowed}}}, got {value!r}")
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
) -> list[float]:
    """Validate a non-empty sequence of finite floats."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence, got {type(value).__name__}")
    n = len(value)
    if n == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and n != expected_len:
        raise ValueError(f"{name} length {n} does not match expected {expected_len}")
    return [
        _require_finite_float(
            item,
            f"{name}[{i}]",
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        for i, item in enumerate(value)
    ]


def _broadcast_float_series(
    value: Any,
    name: str,
    n_steps: int,
    *,
    default: float | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> list[float]:
    """Accept either a scalar float/int (broadcast to n_steps) or a length-n_steps sequence."""
    if value is None:
        if default is None:
            raise ValueError(f"{name} is required")
        return [default] * n_steps
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite real number or sequence, got bool")
    if isinstance(value, (int, float)):
        scalar = _require_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
            strict_max=strict_max,
        )
        return [scalar] * n_steps
    return _require_float_sequence(
        value,
        name,
        expected_len=n_steps,
        min_value=min_value,
        max_value=max_value,
        strict_min=strict_min,
        strict_max=strict_max,
    )


def _pearson_correlation(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Compute exact Pearson correlation coefficient, returning 0.0 on zero variance."""
    n = len(xs)
    if n < 2 or len(ys) != n:
        return 0.0
    mean_x = math.fsum(xs) / float(n)
    mean_y = math.fsum(ys) / float(n)
    dx = [x - mean_x for x in xs]
    dy = [y - mean_y for y in ys]
    var_x = math.fsum(v * v for v in dx)
    var_y = math.fsum(v * v for v in dy)
    if var_x <= 0.0 or var_y <= 0.0:
        return 0.0
    cov = math.fsum(a * b for a, b in zip(dx, dy, strict=True))
    corr = cov / math.sqrt(var_x * var_y)
    return max(-1.0, min(1.0, corr))


def _annuity_factor(discount_rate: float, lifetime_years: int) -> float:
    """Compute discrete-time present value annuity factor sum_{y=1..N} (1+r)^(-y)."""
    if discount_rate == 0.0:
        return float(lifetime_years)
    return (1.0 - (1.0 + discount_rate) ** (-lifetime_years)) / discount_rate


def _capital_recovery_factor(discount_rate: float, lifetime_years: int) -> float:
    """Compute capital recovery factor CRF(r, N) = 1 / annuity_factor(r, N)."""
    return 1.0 / _annuity_factor(discount_rate, lifetime_years)


# ---------------------------------------------------------------------------
# Internal Data Structures for Subsea Cable & Slope Trick DP
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CableStepSpec:
    """Precomputed subsea cable parameters for a single timestep."""

    thermal_derating_factor: float
    i_max_a: float
    i_charging_a: float
    i_active_max_a: float
    p_active_max_mw: float
    p_effective_max_mw: float
    a0_no_load_mw: float
    a1_linear: float
    a2_quad_per_mw: float
    pwl_segment_mw: float
    pwl_efficiencies: tuple[float, ...]


@dataclass(frozen=True)
class _SinkSpec:
    """Single linear revenue piece of single-step concave sink function R_t(A)."""

    marginal_value: float
    capacity: float
    kind: str
    band_index: int
    cable_seg_index: int
    cable_eta: float


@dataclass(frozen=True)
class _StageSegment:
    """Single linear piece of convex stage cost g_t(Delta) on [delta_min, delta_max]."""

    slope: float
    width: float


@dataclass
class _HeapSegment:
    """Mutable segment entry shared between min_heap and max_heap for lazy trimming."""

    scaled_width: float


@dataclass(frozen=True)
class _SlopeTrickSolution:
    """Exact optimal trajectory and dual costates from 1D convex PWL storage DP."""

    soc: list[float]
    delta: list[float]
    shadow_prices: list[float]


# ---------------------------------------------------------------------------
# Exact O(T log T) Two-Heap Convex Piecewise-Linear Bellman DP (Slope Trick)
# ---------------------------------------------------------------------------


def _solve_contiguous_block(
    s_start: float,
    s_min: float,
    s_max: float,
    s_term_min: float,
    s_term_max: float,
    gammas: Sequence[float],
    delta_mins: Sequence[float],
    delta_maxs: Sequence[float],
    stage_segments: Sequence[Sequence[_StageSegment]],
    tie_prefer_high: Sequence[bool],
    step_offset: int,
) -> tuple[list[float], list[float], list[float]]:
    """Solve one contiguous storage block where every gamma_t > 0.

    Minimizes sum_{t=0}^{M-1} g_t(Delta_t) subject to:
      s_0 = s_start,
      s_{t+1} = gammas[t] * s_t + Delta_t,
      s_{t+1} in [s_min, s_max],
      s_M in [s_term_min, s_term_max],
      Delta_t in [delta_mins[t], delta_maxs[t]].

    Returns (soc[0..M], delta[0..M-1], shadow_prices[0..M-1]).
    """
    n_steps = len(gammas)
    if n_steps == 0:
        return [s_start], [], []

    min_heap: list[tuple[float, int, _HeapSegment]] = []
    max_heap: list[tuple[float, int, _HeapSegment]] = []
    seq_counter: int = 0
    x_scale: float = 1.0
    y_scale: float = 1.0

    dom_lo: float = s_start
    dom_hi: float = s_start

    rec_lo: list[float] = [s_start]
    rec_hi: list[float] = [s_start]
    lam_pop_lo: list[float] = []
    lam_pop_hi: list[float] = []

    def _renormalize() -> None:
        nonlocal min_heap, max_heap, x_scale, y_scale, seq_counter
        new_min: list[tuple[float, int, _HeapSegment]] = []
        new_max: list[tuple[float, int, _HeapSegment]] = []
        for s_raw, _, seg in min_heap:
            phys_w = seg.scaled_width * x_scale
            if phys_w > _EPS_WIDTH:
                phys_s = s_raw * y_scale
                new_seg = _HeapSegment(scaled_width=phys_w)
                seq_counter += 1
                new_min.append((phys_s, seq_counter, new_seg))
                new_max.append((-phys_s, seq_counter, new_seg))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        min_heap = new_min
        max_heap = new_max
        x_scale = 1.0
        y_scale = 1.0

    def _push_segment(slope: float, width: float) -> None:
        nonlocal seq_counter
        if width <= _EPS_WIDTH:
            return
        seg = _HeapSegment(scaled_width=width / x_scale)
        s_raw = slope / y_scale
        seq_counter += 1
        heapq.heappush(min_heap, (s_raw, seq_counter, seg))
        heapq.heappush(max_heap, (-s_raw, seq_counter, seg))

    def _trim_left(cut_width: float) -> float:
        rem_scaled = cut_width / x_scale
        eps_scaled = _EPS_WIDTH / x_scale
        last_slope = -math.inf
        while rem_scaled > eps_scaled and min_heap:
            s_raw, _, seg = min_heap[0]
            if seg.scaled_width <= eps_scaled:
                seg.scaled_width = 0.0
                heapq.heappop(min_heap)
                continue
            last_slope = s_raw * y_scale
            if seg.scaled_width <= rem_scaled:
                rem_scaled -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(min_heap)
            else:
                seg.scaled_width -= rem_scaled
                rem_scaled = 0.0
        return last_slope

    def _trim_right(cut_width: float) -> float:
        rem_scaled = cut_width / x_scale
        eps_scaled = _EPS_WIDTH / x_scale
        last_slope = math.inf
        while rem_scaled > eps_scaled and max_heap:
            neg_s_raw, _, seg = max_heap[0]
            if seg.scaled_width <= eps_scaled:
                seg.scaled_width = 0.0
                heapq.heappop(max_heap)
                continue
            last_slope = (-neg_s_raw) * y_scale
            if seg.scaled_width <= rem_scaled:
                rem_scaled -= seg.scaled_width
                seg.scaled_width = 0.0
                heapq.heappop(max_heap)
            else:
                seg.scaled_width -= rem_scaled
                rem_scaled = 0.0
        return last_slope

    # -----------------------------------------------------------------------
    # Forward DP pass: exact infimal convolution + box clamping
    # -----------------------------------------------------------------------
    for t in range(n_steps):
        gamma_t = gammas[t]
        dom_lo = gamma_t * dom_lo + delta_mins[t]
        dom_hi = gamma_t * dom_hi + delta_maxs[t]
        x_scale *= gamma_t
        y_scale /= gamma_t

        if (
            x_scale < _RENORM_SCALE_MIN
            or x_scale > _RENORM_SCALE_MAX
            or y_scale < _RENORM_SCALE_MIN
            or y_scale > _RENORM_SCALE_MAX
        ):
            _renormalize()

        for st_seg in stage_segments[t]:
            _push_segment(st_seg.slope, st_seg.width)

        if dom_hi < s_min - _EPS_FEAS or dom_lo > s_max + _EPS_FEAS:
            raise ValueError(
                f"Infeasible storage dispatch at step {step_offset + t}: "
                f"reachable [{dom_lo:.6f}, {dom_hi:.6f}] does not intersect "
                f"[{s_min:.6f}, {s_max:.6f}]"
            )

        pop_lo = -math.inf
        if dom_lo < s_min:
            cut_l = min(s_min - dom_lo, max(0.0, dom_hi - dom_lo))
            if cut_l > _EPS_WIDTH:
                pop_lo = _trim_left(cut_l)
            dom_lo = s_min

        pop_hi = math.inf
        if dom_hi > s_max:
            cut_r = min(dom_hi - s_max, max(0.0, dom_hi - dom_lo))
            if cut_r > _EPS_WIDTH:
                pop_hi = _trim_right(cut_r)
            dom_hi = s_max

        if dom_hi < dom_lo:
            mid_d = 0.5 * (dom_lo + dom_hi)
            dom_lo = min(max(mid_d, s_min), s_max)
            dom_hi = dom_lo

        if pop_lo > pop_hi:
            mid_p = 0.5 * (pop_lo + pop_hi)
            pop_lo = mid_p
            pop_hi = mid_p

        rec_lo.append(dom_lo)
        rec_hi.append(dom_hi)
        lam_pop_lo.append(pop_lo)
        lam_pop_hi.append(pop_hi)

    # -----------------------------------------------------------------------
    # Terminal optimality on [s_term_min, s_term_max]
    # -----------------------------------------------------------------------
    _renormalize()
    term_lo = max(dom_lo, s_term_min)
    term_hi = min(dom_hi, s_term_max)
    if term_lo > term_hi + _EPS_FEAS:
        raise ValueError(
            f"Infeasible terminal storage constraint: reachable "
            f"[{dom_lo:.6f}, {dom_hi:.6f}] does not intersect "
            f"[{s_term_min:.6f}, {s_term_max:.6f}]"
        )
    if term_lo > term_hi:
        mid_term = 0.5 * (term_lo + term_hi)
        term_lo = mid_term
        term_hi = mid_term

    live_final: list[tuple[float, float]] = []
    for s_raw, _, seg in sorted(min_heap, key=lambda item: item[0]):
        if seg.scaled_width > _EPS_WIDTH:
            live_final.append((s_raw * y_scale, seg.scaled_width * x_scale))

    neg_widths: list[float] = []
    zero_widths: list[float] = []
    for slp, wd in live_final:
        if slp < -_EPS_ZERO:
            neg_widths.append(wd)
        elif slp <= _EPS_ZERO:
            zero_widths.append(wd)

    x_zero_lo = dom_lo + math.fsum(neg_widths)
    x_zero_hi = x_zero_lo + math.fsum(zero_widths)

    def _terminal_subdiff_at(x_target: float) -> tuple[float, float]:
        """Return (left_slope, right_slope) of V_T at x_target."""
        if not live_final:
            return (0.0, 0.0)
        pos = dom_lo
        left_s = -math.inf
        right_s = math.inf
        tol_x = 1e-11 * max(1.0, abs(dom_lo), abs(dom_hi))
        for slp, wd in live_final:
            nxt = pos + wd
            if x_target < pos - tol_x:
                right_s = slp
                break
            if x_target <= nxt + tol_x:
                if x_target > pos + tol_x:
                    left_s = slp
                if x_target < nxt - tol_x:
                    right_s = slp
                    break
            else:
                left_s = slp
            pos = nxt
        return (left_s, right_s)

    if x_zero_hi < term_lo:
        s_term_opt = term_lo
        d_left, d_right = _terminal_subdiff_at(s_term_opt)
        if math.isfinite(d_left):
            mu_term = max(0.0, d_left)
        elif math.isfinite(d_right):
            mu_term = max(0.0, d_right)
        else:
            mu_term = 0.0
    elif x_zero_lo > term_hi:
        s_term_opt = term_hi
        d_left, d_right = _terminal_subdiff_at(s_term_opt)
        if math.isfinite(d_right):
            mu_term = min(0.0, d_right)
        elif math.isfinite(d_left):
            mu_term = min(0.0, d_left)
        else:
            mu_term = 0.0
    else:
        s_term_opt = max(x_zero_lo, term_lo)
        mu_term = 0.0

    # -----------------------------------------------------------------------
    # Backward KKT dual costate propagation
    # -----------------------------------------------------------------------
    shadow_prices: list[float] = [0.0] * n_steps
    forced_lo: list[bool] = [False] * (n_steps + 1)
    forced_hi: list[bool] = [False] * (n_steps + 1)

    mu_curr = mu_term
    for t in range(n_steps - 1, -1, -1):
        p_lo = lam_pop_lo[t]
        p_hi = lam_pop_hi[t]
        tol_lo = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_lo) if math.isfinite(p_lo) else 1.0
        )
        tol_hi = 1e-11 * max(
            1.0, abs(mu_curr), abs(p_hi) if math.isfinite(p_hi) else 1.0
        )

        if mu_curr < p_lo - tol_lo:
            lam_t = p_lo
            forced_lo[t + 1] = True
        elif mu_curr > p_hi + tol_hi:
            lam_t = p_hi
            forced_hi[t + 1] = True
        else:
            lam_t = min(max(mu_curr, p_lo), p_hi)

        shadow_prices[t] = lam_t
        mu_curr = gammas[t] * lam_t

    # -----------------------------------------------------------------------
    # Backward optimal-control tube [tube_a, tube_b] resolving slope ties
    # -----------------------------------------------------------------------
    d_lo_list: list[float] = [0.0] * n_steps
    d_hi_list: list[float] = [0.0] * n_steps
    tube_a: list[float] = [0.0] * (n_steps + 1)
    tube_b: list[float] = [0.0] * (n_steps + 1)
    tube_a[n_steps] = s_term_opt
    tube_b[n_steps] = s_term_opt

    for t in range(n_steps - 1, -1, -1):
        lam_t = shadow_prices[t]
        w_strict: list[float] = []
        w_weak: list[float] = []
        for st_seg in stage_segments[t]:
            tol_s = 1e-10 * max(1.0, abs(lam_t), abs(st_seg.slope))
            if st_seg.slope < lam_t - tol_s:
                w_strict.append(st_seg.width)
                w_weak.append(st_seg.width)
            elif st_seg.slope <= lam_t + tol_s:
                w_weak.append(st_seg.width)

        d_lo_t = delta_mins[t] + math.fsum(w_strict)
        d_hi_t = delta_mins[t] + math.fsum(w_weak)
        d_lo_t = min(max(d_lo_t, delta_mins[t]), delta_maxs[t])
        d_hi_t = min(max(d_hi_t, d_lo_t), delta_maxs[t])
        d_lo_list[t] = d_lo_t
        d_hi_list[t] = d_hi_t

        a_next = tube_a[t + 1]
        b_next = tube_b[t + 1]
        if forced_lo[t + 1]:
            a_next = max(a_next, rec_lo[t + 1])
            b_next = min(b_next, rec_lo[t + 1])
        if forced_hi[t + 1]:
            a_next = max(a_next, rec_hi[t + 1])
            b_next = min(b_next, rec_hi[t + 1])
        a_next = max(a_next, rec_lo[t + 1])
        b_next = min(b_next, rec_hi[t + 1])
        if a_next > b_next:
            mid = 0.5 * (a_next + b_next)
            a_next = mid
            b_next = mid
        tube_a[t + 1] = a_next
        tube_b[t + 1] = b_next

        gamma_t = gammas[t]
        a_prev = (a_next - d_hi_t) / gamma_t
        b_prev = (b_next - d_lo_t) / gamma_t
        a_prev = max(a_prev, rec_lo[t])
        b_prev = min(b_prev, rec_hi[t])
        if a_prev > b_prev:
            mid = 0.5 * (a_prev + b_prev)
            a_prev = mid
            b_prev = mid
        tube_a[t] = a_prev
        tube_b[t] = b_prev

    # -----------------------------------------------------------------------
    # Forward primal trajectory recovery
    # -----------------------------------------------------------------------
    soc_out: list[float] = [s_start]
    delta_out: list[float] = []
    s_curr = s_start

    for t in range(n_steps):
        gamma_t = gammas[t]
        base_next = gamma_t * s_curr
        cand_lo = base_next + d_lo_list[t]
        cand_hi = base_next + d_hi_list[t]
        lo_bound = max(cand_lo, tube_a[t + 1])
        hi_bound = min(cand_hi, tube_b[t + 1])
        if lo_bound <= hi_bound:
            s_next = hi_bound if tie_prefer_high[t] else lo_bound
        else:
            s_next = min(
                max(0.5 * (lo_bound + hi_bound), rec_lo[t + 1]),
                rec_hi[t + 1],
            )
        s_next = min(max(s_next, s_min), s_max)
        delta_t = min(max(s_next - base_next, delta_mins[t]), delta_maxs[t])
        s_next = min(max(base_next + delta_t, s_min), s_max)
        soc_out.append(s_next)
        delta_out.append(delta_t)
        s_curr = s_next

    return soc_out, delta_out, shadow_prices


def _solve_pwl_storage_slope_trick(
    *,
    s_init: float,
    s_min: float,
    s_max: float,
    s_term_min: float,
    s_term_max: float,
    gammas: Sequence[float],
    delta_mins: Sequence[float],
    delta_maxs: Sequence[float],
    stage_segments: Sequence[Sequence[_StageSegment]],
    tie_prefer_high: Sequence[bool],
) -> _SlopeTrickSolution:
    """Solve full-horizon 1D convex PWL storage LP with exact gamma == 0 splitting.

    Any step t with gamma_t == 0.0 decouples s_{t+1} = Delta_t from s_t, splitting
    the horizon into mathematically independent contiguous blocks that each run
    in O(M log M) with zero division by zero.
    """
    n_steps = len(gammas)
    zero_indices = [t for t, g in enumerate(gammas) if g == 0.0]

    if not zero_indices:
        soc, delta, lam = _solve_contiguous_block(
            s_start=s_init,
            s_min=s_min,
            s_max=s_max,
            s_term_min=s_term_min,
            s_term_max=s_term_max,
            gammas=gammas,
            delta_mins=delta_mins,
            delta_maxs=delta_maxs,
            stage_segments=stage_segments,
            tie_prefer_high=tie_prefer_high,
            step_offset=0,
        )
        return _SlopeTrickSolution(soc=soc, delta=delta, shadow_prices=lam)

    # Partition [0, n_steps) into independent blocks starting at 0 and each zero index
    block_starts: list[int] = []
    if zero_indices[0] > 0:
        block_starts.append(0)
    block_starts.extend(zero_indices)

    full_soc: list[float] = [s_init]
    full_delta: list[float] = []
    full_lam: list[float] = []

    for b_idx, start in enumerate(block_starts):
        end = block_starts[b_idx + 1] if b_idx + 1 < len(block_starts) else n_steps
        is_final_block = end == n_steps
        is_reset_block = gammas[start] == 0.0

        blk_gammas = list(gammas[start:end])
        if is_reset_block:
            # s_{start+1} = 0 * s_{start} + Delta_{start} = 1.0 * 0.0 + Delta_{start}
            blk_gammas[0] = 1.0
            blk_s_start = 0.0
        else:
            blk_s_start = s_init

        blk_term_min = s_term_min if is_final_block else s_min
        blk_term_max = s_term_max if is_final_block else s_max

        blk_soc, blk_delta, blk_lam = _solve_contiguous_block(
            s_start=blk_s_start,
            s_min=s_min,
            s_max=s_max,
            s_term_min=blk_term_min,
            s_term_max=blk_term_max,
            gammas=blk_gammas,
            delta_mins=delta_mins[start:end],
            delta_maxs=delta_maxs[start:end],
            stage_segments=stage_segments[start:end],
            tie_prefer_high=tie_prefer_high[start:end],
            step_offset=start,
        )
        full_soc.extend(blk_soc[1:])
        full_delta.extend(blk_delta)
        full_lam.extend(blk_lam)

    return _SlopeTrickSolution(
        soc=full_soc,
        delta=full_delta,
        shadow_prices=full_lam,
    )


# ---------------------------------------------------------------------------
# Stage Cost Builder for Concave Revenue Function R_t(A) + Storage
# ---------------------------------------------------------------------------


def _slice_concave_sinks(
    sinks: Sequence[_SinkSpec],
    a_lo: float,
    a_hi: float,
) -> list[tuple[float, float]]:
    """Return exact (marginal_value, width) pieces of R_t(A) over A in [a_lo, a_hi].

    Pieces are returned in increasing-A order (non-increasing marginal_value).
    Any portion of [a_lo, a_hi] above the sum of positive sink capacities gets
    marginal value 0.0 (free curtailment / venting).
    """
    if a_hi <= a_lo + _EPS_WIDTH:
        return []
    pieces: list[tuple[float, float]] = []
    cursor = 0.0
    for sink in sinks:
        nxt = cursor + sink.capacity
        if nxt > a_lo + _EPS_WIDTH and cursor < a_hi - _EPS_WIDTH:
            seg_lo = max(cursor, a_lo)
            seg_hi = min(nxt, a_hi)
            w = seg_hi - seg_lo
            if w > _EPS_WIDTH:
                pieces.append((sink.marginal_value, w))
        cursor = nxt
        if cursor >= a_hi - _EPS_WIDTH:
            break
    if cursor < a_hi - _EPS_WIDTH:
        tail_lo = max(cursor, a_lo)
        tail_w = a_hi - tail_lo
        if tail_w > _EPS_WIDTH:
            pieces.append((0.0, tail_w))
    return pieces


def _build_storage_stage_segments(
    *,
    available_base: float,
    sinks: Sequence[_SinkSpec],
    u_chg_max: float,
    u_dis_max: float,
    eta_chg: float,
    eta_dis: float,
    deg_chg: float,
    deg_dis: float,
) -> tuple[float, float, list[_StageSegment]]:
    """Build exact convex PWL segments of g_t(Delta) on [delta_min, delta_max].

    Delta = eta_chg * u_chg - u_dis / eta_dis, where:
      - u_chg in [0, min(available_base, u_chg_max)] -> Delta in [0, delta_max]
      - u_dis in [0, u_dis_max] -> Delta in [delta_min, 0]
    and available resource to allocate to sinks is A = available_base - u_chg + u_dis.
    """
    eff_chg_max = min(max(0.0, available_base), max(0.0, u_chg_max))
    eff_dis_max = max(0.0, u_dis_max)
    delta_min = -eff_dis_max / eta_dis
    delta_max = eta_chg * eff_chg_max

    segments: list[_StageSegment] = []

    # 1. Discharging region: Delta in [delta_min, 0], A decreases from base + eff_dis_max to base
    if eff_dis_max > _EPS_WIDTH:
        dis_pieces = _slice_concave_sinks(
            sinks, available_base, available_base + eff_dis_max
        )
        for val, da in reversed(dis_pieces):
            slope = eta_dis * (val - deg_dis)
            width = da / eta_dis
            if width > _EPS_WIDTH:
                segments.append(_StageSegment(slope=slope, width=width))

    # 2. Charging region: Delta in [0, delta_max], A decreases from base to base - eff_chg_max
    if eff_chg_max > _EPS_WIDTH:
        chg_pieces = _slice_concave_sinks(
            sinks, available_base - eff_chg_max, available_base
        )
        for val, da in reversed(chg_pieces):
            slope = (val + deg_chg) / eta_chg
            width = eta_chg * da
            if width > _EPS_WIDTH:
                segments.append(_StageSegment(slope=slope, width=width))

    return delta_min, delta_max, segments


# ---------------------------------------------------------------------------
# Subsystem 1: Offshore Hybrid Generation Physics (Wind + Floating PV)
# ---------------------------------------------------------------------------


def compute_offshore_hybrid_generation(
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute offshore wind + floating solar PV hybrid array power and telemetry.

    Required keys in `params`:
    - `wind_speed_m_s`: sequence of hub-height wind speeds [m/s] (>= 0)
    - `wind_rated_mw`: total wind farm rated capacity [MW] (>= 0)

    Optional keys in `params`:
    - `dt_hours`: scalar or sequence of timestep durations [h] (default 1.0, > 0)
    - `wind_cut_in_m_s`: cut-in wind speed [m/s] (default 3.0, >= 0)
    - `wind_rated_m_s`: rated wind speed [m/s] (default 12.0, > cut-in)
    - `wind_cut_out_m_s`: storm cut-out wind speed [m/s] (default 25.0, > rated)
    - `air_density_kg_m3`: scalar or sequence [kg/m^3] (default 1.225, > 0)
    - `wind_wake_loss_fraction`: array wake loss in [0, 1) (default 0.08)
    - `wind_array_efficiency`: inter-array electrical efficiency in (0, 1] (default 0.985)
    - `wind_availability`: wind farm availability in [0, 1] (default 0.97)
    - `fpv_dc_capacity_mw`: floating PV DC rated capacity [MWp] (default 0.0, >= 0)
    - `fpv_ac_capacity_mw`: floating PV AC inverter cap [MW] (default fpv_dc_capacity_mw)
    - `irradiance_w_m2`: scalar or sequence of POA irradiance [W/m^2] (default 0.0, >= 0)
    - `ambient_temp_c`: scalar or sequence of ambient air temp [C] (default 12.0)
    - `sea_surface_temp_c`: scalar or sequence of sea surface temp [C] (default ambient_temp_c)
    - `significant_wave_height_m`: scalar or sequence H_s [m] (default 0.0, >= 0)
    - `fpv_water_coupling_alpha`: thermal sink water weight in [0, 1] (default 0.55)
    - `fpv_faiman_u0`: marine Faiman constant U0 [W/(m^2*K)] (default 31.0, > 0)
    - `fpv_faiman_u1`: marine Faiman wind coeff U1 [W/(m^2*K*(m/s))] (default 7.2, >= 0)
    - `fpv_land_ref_u0`: uncooled land ref U0 for cooling gain calc (default 25.0, > 0)
    - `fpv_land_ref_u1`: uncooled land ref U1 for cooling gain calc (default 6.84, >= 0)
    - `fpv_surface_wind_factor`: hub-to-surface wind scaling in [0, 1] (default 0.65)
    - `fpv_temp_coeff_per_c`: PV power temp coefficient [1/C] (default -0.0035, <= 0)
    - `fpv_albedo_boost_fraction`: marine reflection/bifacial boost >= 0 (default 0.03)
    - `fpv_wave_tilt_loss_per_m`: fractional power loss per m of H_s >= 0 (default 0.025)
    - `fpv_soiling_loss_fraction`: salt/bird soiling loss in [0, 1) (default 0.02)
    - `fpv_bos_efficiency`: FPV inverter/BOS efficiency in (0, 1] (default 0.95)
    - `fpv_availability`: FPV availability in [0, 1] (default 0.98)
    - `export_cable_rating_mw`: optional scalar or sequence [MW] for raw exceedance KPI
    """
    cfg = _require_mapping(params, "params")

    wind_speeds = _require_float_sequence(
        cfg.get("wind_speed_m_s"), "wind_speed_m_s", min_value=0.0
    )
    n_steps = len(wind_speeds)

    dt_hours = _broadcast_float_series(
        cfg.get("dt_hours"),
        "dt_hours",
        n_steps,
        default=1.0,
        min_value=0.0,
        strict_min=True,
    )
    wind_rated_mw = _require_finite_float(
        cfg.get("wind_rated_mw"), "wind_rated_mw", min_value=0.0
    )
    wind_cut_in = _require_finite_float(
        cfg.get("wind_cut_in_m_s", 3.0), "wind_cut_in_m_s", min_value=0.0
    )
    wind_rated_v = _require_finite_float(
        cfg.get("wind_rated_m_s", 12.0),
        "wind_rated_m_s",
        min_value=wind_cut_in,
        strict_min=True,
    )
    wind_cut_out = _require_finite_float(
        cfg.get("wind_cut_out_m_s", 25.0),
        "wind_cut_out_m_s",
        min_value=wind_rated_v,
        strict_min=True,
    )
    air_density = _broadcast_float_series(
        cfg.get("air_density_kg_m3"),
        "air_density_kg_m3",
        n_steps,
        default=STANDARD_AIR_DENSITY_KG_M3,
        min_value=0.0,
        strict_min=True,
    )
    wake_loss = _require_finite_float(
        cfg.get("wind_wake_loss_fraction", 0.08),
        "wind_wake_loss_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    wind_array_eff = _require_finite_float(
        cfg.get("wind_array_efficiency", 0.985),
        "wind_array_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    wind_avail = _require_finite_float(
        cfg.get("wind_availability", 0.97),
        "wind_availability",
        min_value=0.0,
        max_value=1.0,
    )

    fpv_dc_mw = _require_finite_float(
        cfg.get("fpv_dc_capacity_mw", 0.0), "fpv_dc_capacity_mw", min_value=0.0
    )
    fpv_ac_mw = _require_finite_float(
        cfg.get("fpv_ac_capacity_mw", fpv_dc_mw), "fpv_ac_capacity_mw", min_value=0.0
    )
    irradiance = _broadcast_float_series(
        cfg.get("irradiance_w_m2"),
        "irradiance_w_m2",
        n_steps,
        default=0.0,
        min_value=0.0,
    )
    ambient_temp = _broadcast_float_series(
        cfg.get("ambient_temp_c"), "ambient_temp_c", n_steps, default=12.0
    )
    sea_temp_raw = cfg.get("sea_surface_temp_c")
    sea_temp = (
        list(ambient_temp)
        if sea_temp_raw is None
        else _broadcast_float_series(sea_temp_raw, "sea_surface_temp_c", n_steps)
    )
    wave_height = _broadcast_float_series(
        cfg.get("significant_wave_height_m"),
        "significant_wave_height_m",
        n_steps,
        default=0.0,
        min_value=0.0,
    )
    water_alpha = _require_finite_float(
        cfg.get("fpv_water_coupling_alpha", 0.55),
        "fpv_water_coupling_alpha",
        min_value=0.0,
        max_value=1.0,
    )
    u0_marine = _require_finite_float(
        cfg.get("fpv_faiman_u0", 31.0), "fpv_faiman_u0", min_value=0.0, strict_min=True
    )
    u1_marine = _require_finite_float(
        cfg.get("fpv_faiman_u1", 7.2), "fpv_faiman_u1", min_value=0.0
    )
    u0_land = _require_finite_float(
        cfg.get("fpv_land_ref_u0", 25.0),
        "fpv_land_ref_u0",
        min_value=0.0,
        strict_min=True,
    )
    u1_land = _require_finite_float(
        cfg.get("fpv_land_ref_u1", 6.84), "fpv_land_ref_u1", min_value=0.0
    )
    surface_wind_factor = _require_finite_float(
        cfg.get("fpv_surface_wind_factor", 0.65),
        "fpv_surface_wind_factor",
        min_value=0.0,
        max_value=1.0,
    )
    temp_coeff = _require_finite_float(
        cfg.get("fpv_temp_coeff_per_c", -0.0035),
        "fpv_temp_coeff_per_c",
        max_value=0.0,
    )
    albedo_boost = _require_finite_float(
        cfg.get("fpv_albedo_boost_fraction", 0.03),
        "fpv_albedo_boost_fraction",
        min_value=0.0,
    )
    wave_tilt_loss = _require_finite_float(
        cfg.get("fpv_wave_tilt_loss_per_m", 0.025),
        "fpv_wave_tilt_loss_per_m",
        min_value=0.0,
    )
    soiling_loss = _require_finite_float(
        cfg.get("fpv_soiling_loss_fraction", 0.02),
        "fpv_soiling_loss_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    fpv_bos_eff = _require_finite_float(
        cfg.get("fpv_bos_efficiency", 0.95),
        "fpv_bos_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    fpv_avail = _require_finite_float(
        cfg.get("fpv_availability", 0.98),
        "fpv_availability",
        min_value=0.0,
        max_value=1.0,
    )

    export_rating_raw = cfg.get("export_cable_rating_mw")
    export_rating: list[float] | None = (
        None
        if export_rating_raw is None
        else _broadcast_float_series(
            export_rating_raw, "export_cable_rating_mw", n_steps, min_value=0.0
        )
    )

    wind_derating = (1.0 - wake_loss) * wind_array_eff * wind_avail
    v_in3 = wind_cut_in**3
    v_rated3_minus_in3 = (wind_rated_v**3) - v_in3
    fpv_static_mult = (1.0 + albedo_boost) * (1.0 - soiling_loss) * fpv_bos_eff

    wind_power_mw: list[float] = []
    fpv_power_mw: list[float] = []
    hybrid_power_mw: list[float] = []
    fpv_cell_temp_c: list[float] = []
    fpv_temp_derating: list[float] = []
    fpv_wave_derating: list[float] = []

    wind_energy_parts: list[float] = []
    fpv_energy_parts: list[float] = []
    fpv_uncooled_energy_parts: list[float] = []
    hybrid_energy_parts: list[float] = []
    exceedance_wind_parts: list[float] = []
    exceedance_hybrid_parts: list[float] = []
    storm_cutout_hours_parts: list[float] = []

    for t in range(n_steps):
        dt = dt_hours[t]
        v_hub = wind_speeds[t]

        # IEC 61400-12-1 air-density-adjusted wind power curve
        if v_hub > wind_cut_out:
            p_wind_gross = 0.0
            storm_cutout_hours_parts.append(dt)
        elif v_hub < wind_cut_in:
            p_wind_gross = 0.0
        else:
            v_eq = v_hub * (
                (air_density[t] / STANDARD_AIR_DENSITY_KG_M3) ** (1.0 / 3.0)
            )
            if v_eq < wind_cut_in:
                p_wind_gross = 0.0
            elif v_eq >= wind_rated_v:
                p_wind_gross = wind_rated_mw
            else:
                frac = ((v_eq**3) - v_in3) / v_rated3_minus_in3
                p_wind_gross = wind_rated_mw * frac
        p_wind = p_wind_gross * wind_derating

        # Floating PV marine water-cooled Faiman cell temperature & wave-tilt model
        g_poa = irradiance[t]
        v_surf = v_hub * surface_wind_factor
        t_sink = (1.0 - water_alpha) * ambient_temp[t] + water_alpha * sea_temp[t]
        t_cell = t_sink + g_poa / (u0_marine + u1_marine * v_surf)
        f_temp = max(0.0, 1.0 + temp_coeff * (t_cell - STC_CELL_TEMP_C))
        f_wave = max(0.0, 1.0 - wave_tilt_loss * wave_height[t])

        if fpv_dc_mw > 0.0 and fpv_ac_mw > 0.0 and g_poa > 0.0:
            p_fpv_dc = (
                fpv_dc_mw
                * (g_poa / STC_IRRADIANCE_W_M2)
                * fpv_static_mult
                * f_temp
                * f_wave
            )
            p_fpv = min(fpv_ac_mw, p_fpv_dc) * fpv_avail

            # Uncooled land reference cell temperature for water-cooling gain KPI
            t_cell_land = ambient_temp[t] + g_poa / (u0_land + u1_land * v_surf)
            f_temp_land = max(0.0, 1.0 + temp_coeff * (t_cell_land - STC_CELL_TEMP_C))
            p_fpv_land = (
                min(
                    fpv_ac_mw,
                    fpv_dc_mw
                    * (g_poa / STC_IRRADIANCE_W_M2)
                    * fpv_static_mult
                    * f_temp_land
                    * f_wave,
                )
                * fpv_avail
            )
        else:
            p_fpv = 0.0
            p_fpv_land = 0.0

        p_hyb = p_wind + p_fpv

        wind_power_mw.append(p_wind)
        fpv_power_mw.append(p_fpv)
        hybrid_power_mw.append(p_hyb)
        fpv_cell_temp_c.append(t_cell)
        fpv_temp_derating.append(f_temp)
        fpv_wave_derating.append(f_wave)

        wind_energy_parts.append(p_wind * dt)
        fpv_energy_parts.append(p_fpv * dt)
        fpv_uncooled_energy_parts.append(p_fpv_land * dt)
        hybrid_energy_parts.append(p_hyb * dt)

        if export_rating is not None:
            cap_t = export_rating[t]
            exceedance_wind_parts.append(max(0.0, p_wind - cap_t) * dt)
            exceedance_hybrid_parts.append(max(0.0, p_hyb - cap_t) * dt)

    total_hours = math.fsum(dt_hours)
    wind_energy_mwh = math.fsum(wind_energy_parts)
    fpv_energy_mwh = math.fsum(fpv_energy_parts)
    fpv_uncooled_mwh = math.fsum(fpv_uncooled_energy_parts)
    hybrid_energy_mwh = math.fsum(hybrid_energy_parts)
    cooling_gain_mwh = fpv_energy_mwh - fpv_uncooled_mwh

    wind_cf = (
        wind_energy_mwh / (wind_rated_mw * total_hours) if wind_rated_mw > 0.0 else 0.0
    )
    fpv_cf = fpv_energy_mwh / (fpv_dc_mw * total_hours) if fpv_dc_mw > 0.0 else 0.0
    total_installed_mw = wind_rated_mw + fpv_ac_mw
    hybrid_cf = (
        hybrid_energy_mwh / (total_installed_mw * total_hours)
        if total_installed_mw > 0.0
        else 0.0
    )
    corr = _pearson_correlation(wind_power_mw, fpv_power_mw)

    raw_exceedance_wind_mwh = (
        math.fsum(exceedance_wind_parts) if export_rating is not None else 0.0
    )
    raw_exceedance_hybrid_mwh = (
        math.fsum(exceedance_hybrid_parts) if export_rating is not None else 0.0
    )

    return {
        "n_steps": n_steps,
        "total_hours": total_hours,
        "wind_power_mw": wind_power_mw,
        "fpv_power_mw": fpv_power_mw,
        "hybrid_power_mw": hybrid_power_mw,
        "fpv_cell_temp_c": fpv_cell_temp_c,
        "fpv_temp_derating_factor": fpv_temp_derating,
        "fpv_wave_derating_factor": fpv_wave_derating,
        "wind_energy_mwh": wind_energy_mwh,
        "fpv_energy_mwh": fpv_energy_mwh,
        "hybrid_energy_mwh": hybrid_energy_mwh,
        "fpv_water_cooling_gain_mwh": cooling_gain_mwh,
        "wind_capacity_factor": wind_cf,
        "fpv_capacity_factor": fpv_cf,
        "hybrid_capacity_factor": hybrid_cf,
        "peak_wind_mw": max(wind_power_mw),
        "peak_fpv_mw": max(fpv_power_mw),
        "peak_hybrid_mw": max(hybrid_power_mw),
        "storm_cutout_hours": math.fsum(storm_cutout_hours_parts),
        "wind_pv_pearson_correlation": corr,
        "complementarity_index": 1.0 - corr,
        "raw_cable_exceedance_wind_mwh": raw_exceedance_wind_mwh,
        "raw_cable_exceedance_hybrid_mwh": raw_exceedance_hybrid_mwh,
    }


# ---------------------------------------------------------------------------
# Subsystem 2: Subsea Export Cable Physics (HVAC & HVDC-VSC + IEC 60287)
# ---------------------------------------------------------------------------


def _build_cable_specs(
    cable_cfg: Mapping[str, Any],
    n_steps: int,
) -> tuple[str, int, list[_CableStepSpec]]:
    """Validate subsea cable configuration and build per-step physics & PWL specs."""
    tech = _require_str_choice(
        cable_cfg.get("technology"), "cable.technology", _VALID_CABLE_TECHS
    )
    cable_length_km = _require_finite_float(
        cable_cfg.get("cable_length_km"),
        "cable.cable_length_km",
        min_value=0.0,
        strict_min=True,
    )
    n_circuits = _require_int(
        cable_cfg.get("n_circuits", 1), "cable.n_circuits", min_value=1
    )
    rated_current_a = _require_finite_float(
        cable_cfg.get("rated_current_a"),
        "cable.rated_current_a",
        min_value=0.0,
        strict_min=True,
    )
    resistance_ohm_per_km = _require_finite_float(
        cable_cfg.get("resistance_ohm_per_km"),
        "cable.resistance_ohm_per_km",
        min_value=0.0,
    )
    pwl_segments = _require_int(
        cable_cfg.get("export_pwl_segments", DEFAULT_EXPORT_PWL_SEGMENTS),
        "cable.export_pwl_segments",
        min_value=1,
        max_value=64,
    )

    # IEC 60287 seabed ambient temperature thermal ampacity derating
    max_cond_temp_c = _require_finite_float(
        cable_cfg.get("max_conductor_temp_c", DEFAULT_CABLE_MAX_TEMP_C),
        "cable.max_conductor_temp_c",
        min_value=20.0,
        max_value=150.0,
    )
    ref_seabed_temp_c = _require_finite_float(
        cable_cfg.get("ref_seabed_temp_c", DEFAULT_SEABED_REF_TEMP_C),
        "cable.ref_seabed_temp_c",
        min_value=-5.0,
        max_value=max_cond_temp_c,
        strict_max=True,
    )
    seabed_temps = _broadcast_float_series(
        cable_cfg.get("seabed_temp_c"),
        "cable.seabed_temp_c",
        n_steps,
        default=ref_seabed_temp_c,
        min_value=-5.0,
        max_value=max_cond_temp_c,
    )
    temp_rise_ref = max_cond_temp_c - ref_seabed_temp_c

    if tech == "hvac":
        voltage_kv = _require_finite_float(
            cable_cfg.get("voltage_kv"),
            "cable.voltage_kv",
            min_value=0.0,
            strict_min=True,
        )
        frequency_hz = _require_finite_float(
            cable_cfg.get("frequency_hz", DEFAULT_HVAC_FREQ_HZ),
            "cable.frequency_hz",
            min_value=0.0,
            strict_min=True,
        )
        capacitance_uf_per_km = _require_finite_float(
            cable_cfg.get("capacitance_uf_per_km", 0.18),
            "cable.capacitance_uf_per_km",
            min_value=0.0,
        )
        reactive_comp = _require_finite_float(
            cable_cfg.get("reactive_compensation_fraction", 0.0),
            "cable.reactive_compensation_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        dielectric_loss_mw = _require_finite_float(
            cable_cfg.get("dielectric_loss_mw", 0.0),
            "cable.dielectric_loss_mw",
            min_value=0.0,
        )

        omega = TWO_PI * frequency_hz
        v_phase_v = (voltage_kv * 1_000.0) / SQRT_3
        c_f_per_km = capacitance_uf_per_km * 1e-6
        i_charging_uncomp = omega * c_f_per_km * v_phase_v * cable_length_km
        i_charging = (1.0 - reactive_comp) * i_charging_uncomp

        # Distributed charging ohmic loss along length: (1/3) * 3 * N_c * I_c^2 * R' * L * 1e-6
        charging_ohmic_mw = (
            float(n_circuits)
            * (i_charging**2)
            * resistance_ohm_per_km
            * cable_length_km
            * 1e-6
        )
        a0_const = charging_ohmic_mw + dielectric_loss_mw
        a1_const = 0.0
        a2_const = (resistance_ohm_per_km * cable_length_km) / (
            float(n_circuits) * (voltage_kv**2)
        )

        specs: list[_CableStepSpec] = []
        for t in range(n_steps):
            t_amb = seabed_temps[t]
            k_therm = (
                0.0
                if t_amb >= max_cond_temp_c
                else math.sqrt((max_cond_temp_c - t_amb) / temp_rise_ref)
            )
            i_max_t = rated_current_a * k_therm
            i_act_sq = (i_max_t**2) - (i_charging**2)
            i_act_max = math.sqrt(i_act_sq) if i_act_sq > 0.0 else 0.0
            p_act_max = float(n_circuits) * SQRT_3 * voltage_kv * i_act_max * 1e-3

            # Cap at peak transferable power (1 - a1) / (2 * a2) so delivered power is non-decreasing
            if a2_const > 0.0:
                p_peak = max(0.0, (1.0 - a1_const) / (2.0 * a2_const))
                p_eff_max = min(p_act_max, p_peak)
            else:
                p_eff_max = p_act_max

            seg_w = p_eff_max / float(pwl_segments) if p_eff_max > 0.0 else 0.0
            etas = tuple(
                max(
                    0.0,
                    (1.0 - a1_const) - a2_const * float(2 * k + 1) * seg_w,
                )
                for k in range(pwl_segments)
            )
            specs.append(
                _CableStepSpec(
                    thermal_derating_factor=k_therm,
                    i_max_a=i_max_t,
                    i_charging_a=i_charging,
                    i_active_max_a=i_act_max,
                    p_active_max_mw=p_act_max,
                    p_effective_max_mw=p_eff_max,
                    a0_no_load_mw=a0_const,
                    a1_linear=a1_const,
                    a2_quad_per_mw=a2_const,
                    pwl_segment_mw=seg_w,
                    pwl_efficiencies=etas,
                )
            )
        return tech, pwl_segments, specs

    # HVDC-VSC bipolar export cable
    dc_voltage_kv = _require_finite_float(
        cable_cfg.get("dc_voltage_kv", cable_cfg.get("voltage_kv")),
        "cable.dc_voltage_kv",
        min_value=0.0,
        strict_min=True,
    )
    n_converter_stations = _require_int(
        cable_cfg.get("n_converter_stations", 2),
        "cable.n_converter_stations",
        min_value=1,
    )
    conv_c0 = _require_finite_float(
        cable_cfg.get("converter_no_load_loss_fraction", 0.0025),
        "cable.converter_no_load_loss_fraction",
        min_value=0.0,
        max_value=0.25,
    )
    conv_c1 = _require_finite_float(
        cable_cfg.get("converter_linear_loss_fraction", 0.0035),
        "cable.converter_linear_loss_fraction",
        min_value=0.0,
        max_value=0.25,
    )
    conv_c2 = _require_finite_float(
        cable_cfg.get("converter_quad_loss_fraction", 0.0040),
        "cable.converter_quad_loss_fraction",
        min_value=0.0,
        max_value=0.25,
    )
    if float(n_converter_stations) * conv_c1 >= 1.0:
        raise ValueError(
            "cable.n_converter_stations * converter_linear_loss_fraction must be < 1.0"
        )

    p_ref_cable_mw = float(n_circuits) * dc_voltage_kv * rated_current_a * 1e-3
    conv_rated_mw = _require_finite_float(
        cable_cfg.get("converter_rated_mw", p_ref_cable_mw),
        "cable.converter_rated_mw",
        min_value=0.0,
        strict_min=True,
    )

    a0_dc = float(n_converter_stations) * conv_c0 * conv_rated_mw
    a1_dc = float(n_converter_stations) * conv_c1
    # Two conductors (positive + negative pole) per bipolar DC circuit
    a2_dc = (float(n_converter_stations) * conv_c2 / conv_rated_mw) + (
        2.0 * resistance_ohm_per_km * cable_length_km
    ) / (float(n_circuits) * (dc_voltage_kv**2))

    specs = []
    for t in range(n_steps):
        t_amb = seabed_temps[t]
        k_therm = (
            0.0
            if t_amb >= max_cond_temp_c
            else math.sqrt((max_cond_temp_c - t_amb) / temp_rise_ref)
        )
        i_max_t = rated_current_a * k_therm
        p_cable_max = float(n_circuits) * dc_voltage_kv * i_max_t * 1e-3
        p_act_max = min(p_cable_max, conv_rated_mw)

        if a2_dc > 0.0:
            p_peak = max(0.0, (1.0 - a1_dc) / (2.0 * a2_dc))
            p_eff_max = min(p_act_max, p_peak)
        else:
            p_eff_max = p_act_max

        seg_w = p_eff_max / float(pwl_segments) if p_eff_max > 0.0 else 0.0
        etas = tuple(
            max(0.0, (1.0 - a1_dc) - a2_dc * float(2 * k + 1) * seg_w)
            for k in range(pwl_segments)
        )
        specs.append(
            _CableStepSpec(
                thermal_derating_factor=k_therm,
                i_max_a=i_max_t,
                i_charging_a=0.0,
                i_active_max_a=i_max_t,
                p_active_max_mw=p_act_max,
                p_effective_max_mw=p_eff_max,
                a0_no_load_mw=a0_dc,
                a1_linear=a1_dc,
                a2_quad_per_mw=a2_dc,
                pwl_segment_mw=seg_w,
                pwl_efficiencies=etas,
            )
        )
    return tech, pwl_segments, specs


def _evaluate_pwl_delivered_mw(spec: _CableStepSpec, sent_mw: float) -> float:
    """Compute variable delivered power [MW] on the concave PWL cable loss curve."""
    if sent_mw <= 0.0 or spec.pwl_segment_mw <= 0.0:
        return 0.0
    rem = min(sent_mw, spec.p_effective_max_mw)
    parts: list[float] = []
    seg_w = spec.pwl_segment_mw
    for eta in spec.pwl_efficiencies:
        if rem <= 0.0:
            break
        take = min(rem, seg_w)
        parts.append(take * eta)
        rem -= take
    return math.fsum(parts)


def evaluate_subsea_export_cable(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate subsea HVAC or HVDC-VSC export cable capacity, losses, and PWL curve.

    Accepts all cable parameters directly in `params` plus optional:
    - `sent_power_mw`: sequence of sending-end active power [MW] (>= 0)
    - `dt_hours`: scalar or sequence of timestep durations [h] (default 1.0, > 0)
    - `n_steps`: int length if `sent_power_mw` and sequence `seabed_temp_c` are omitted (default 1)
    """
    cfg = _require_mapping(params, "params")

    sent_raw = cfg.get("sent_power_mw")
    seabed_raw = cfg.get("seabed_temp_c")
    sent_series: list[float] | None
    if sent_raw is not None:
        parsed_sent = _require_float_sequence(sent_raw, "sent_power_mw", min_value=0.0)
        sent_series = parsed_sent
        n_steps = len(parsed_sent)
    elif isinstance(seabed_raw, Sequence) and not isinstance(seabed_raw, (str, bytes)):
        sent_series = None
        n_steps = len(seabed_raw)
        if n_steps == 0:
            raise ValueError("seabed_temp_c must be non-empty")
    else:
        sent_series = None
        n_steps = _require_int(cfg.get("n_steps", 1), "n_steps", min_value=1)

    dt_hours = _broadcast_float_series(
        cfg.get("dt_hours"),
        "dt_hours",
        n_steps,
        default=1.0,
        min_value=0.0,
        strict_min=True,
    )
    tech, pwl_segments, specs = _build_cable_specs(cfg, n_steps)

    eff_caps = [s.p_effective_max_mw for s in specs]
    act_caps = [s.p_active_max_mw for s in specs]
    therm_factors = [s.thermal_derating_factor for s in specs]
    i_max_series = [s.i_max_a for s in specs]
    i_act_series = [s.i_active_max_a for s in specs]
    no_load_mw_series = [s.a0_no_load_mw for s in specs]

    result: dict[str, Any] = {
        "technology": tech,
        "n_steps": n_steps,
        "export_pwl_segments": pwl_segments,
        "charging_reactive_current_a": specs[0].i_charging_a,
        "thermal_derating_factor": therm_factors,
        "max_current_a": i_max_series,
        "active_max_current_a": i_act_series,
        "active_capacity_mw": act_caps,
        "effective_active_capacity_mw": eff_caps,
        "mean_effective_capacity_mw": math.fsum(eff_caps) / float(n_steps),
        "min_effective_capacity_mw": min(eff_caps),
        "max_effective_capacity_mw": max(eff_caps),
        "no_load_loss_mw": no_load_mw_series,
        "linear_loss_coeff": specs[0].a1_linear,
        "quadratic_loss_coeff_per_mw": specs[0].a2_quad_per_mw,
        "pwl_segment_mw": [s.pwl_segment_mw for s in specs],
        "pwl_efficiencies": [list(s.pwl_efficiencies) for s in specs],
    }

    if sent_series is not None:
        clamped_sent: list[float] = []
        clipped_mw: list[float] = []
        cont_var_loss_mw: list[float] = []
        cont_total_loss_mw: list[float] = []
        cont_var_del_mw: list[float] = []
        cont_net_del_mw: list[float] = []
        pwl_var_del_mw: list[float] = []

        sent_mwh_parts: list[float] = []
        clipped_mwh_parts: list[float] = []
        cont_var_loss_mwh_parts: list[float] = []
        no_load_mwh_parts: list[float] = []
        cont_var_del_mwh_parts: list[float] = []
        pwl_var_del_mwh_parts: list[float] = []
        cap_mwh_parts: list[float] = []

        for t in range(n_steps):
            sp = specs[t]
            dt = dt_hours[t]
            p_req = sent_series[t]
            p_sent = min(p_req, sp.p_effective_max_mw)
            p_clip = max(0.0, p_req - p_sent)

            p_var_loss = sp.a1_linear * p_sent + sp.a2_quad_per_mw * (p_sent**2)
            p_tot_loss = sp.a0_no_load_mw + p_var_loss
            p_var_del = max(0.0, p_sent - p_var_loss)
            p_net_del = p_var_del - sp.a0_no_load_mw
            p_pwl_del = _evaluate_pwl_delivered_mw(sp, p_sent)

            clamped_sent.append(p_sent)
            clipped_mw.append(p_clip)
            cont_var_loss_mw.append(p_var_loss)
            cont_total_loss_mw.append(p_tot_loss)
            cont_var_del_mw.append(p_var_del)
            cont_net_del_mw.append(p_net_del)
            pwl_var_del_mw.append(p_pwl_del)

            sent_mwh_parts.append(p_sent * dt)
            clipped_mwh_parts.append(p_clip * dt)
            cont_var_loss_mwh_parts.append(p_var_loss * dt)
            no_load_mwh_parts.append(sp.a0_no_load_mw * dt)
            cont_var_del_mwh_parts.append(p_var_del * dt)
            pwl_var_del_mwh_parts.append(p_pwl_del * dt)
            cap_mwh_parts.append(sp.p_effective_max_mw * dt)

        sent_mwh = math.fsum(sent_mwh_parts)
        var_loss_mwh = math.fsum(cont_var_loss_mwh_parts)
        no_load_mwh = math.fsum(no_load_mwh_parts)
        total_loss_mwh = var_loss_mwh + no_load_mwh
        cont_del_mwh = math.fsum(cont_var_del_mwh_parts)
        pwl_del_mwh = math.fsum(pwl_var_del_mwh_parts)
        cap_mwh = math.fsum(cap_mwh_parts)

        result.update(
            {
                "clamped_sent_power_mw": clamped_sent,
                "clipped_power_mw": clipped_mw,
                "variable_loss_mw": cont_var_loss_mw,
                "total_loss_mw": cont_total_loss_mw,
                "variable_delivered_mw": cont_var_del_mw,
                "net_delivered_mw": cont_net_del_mw,
                "pwl_variable_delivered_mw": pwl_var_del_mw,
                "sent_energy_mwh": sent_mwh,
                "clipped_energy_mwh": math.fsum(clipped_mwh_parts),
                "variable_loss_mwh": var_loss_mwh,
                "no_load_loss_mwh": no_load_mwh,
                "total_loss_mwh": total_loss_mwh,
                "variable_delivered_mwh": cont_del_mwh,
                "net_delivered_mwh": cont_del_mwh - no_load_mwh,
                "pwl_variable_delivered_mwh": pwl_del_mwh,
                "pwl_vs_continuous_loss_diff_mwh": cont_del_mwh - pwl_del_mwh,
                "loss_pct_of_sent": (
                    100.0 * total_loss_mwh / sent_mwh if sent_mwh > 0.0 else 0.0
                ),
                "cable_load_factor": sent_mwh / cap_mwh if cap_mwh > 0.0 else 0.0,
            }
        )

    return result


# ---------------------------------------------------------------------------
# Subsystem 3A: Exact Hybrid Electrical Bus + BESS + Electrolysis Dispatch
# ---------------------------------------------------------------------------


def _build_electrical_step_sinks(
    *,
    cable_spec: _CableStepSpec,
    dt_h: float,
    spot_price: float,
    export_var_cost: float,
    electrolyser_location: str,
    el_band_caps_mwh: tuple[float, ...],
    el_band_secs_mwh_per_kg: tuple[float, ...],
    h2_price: float,
    el_var_om_eur_per_kg: float,
) -> list[_SinkSpec]:
    """Construct exact sorted positive-value sinks of R_t(A) for one timestep.

    Returns sinks in non-increasing order of marginal value (EUR/MWh sent from bus).
    Negative-value sinks are excluded because zero-cost curtailment dominates them.
    """
    sinks: list[_SinkSpec] = []
    seg_mwh = cable_spec.pwl_segment_mw * dt_h

    if electrolyser_location == "offshore":
        # Subsea export cable segments compete directly with offshore electrolyser
        if seg_mwh > _EPS_WIDTH:
            for k, eta_k in enumerate(cable_spec.pwl_efficiencies):
                val = spot_price * eta_k - export_var_cost
                if val > 0.0:
                    sinks.append(
                        _SinkSpec(
                            marginal_value=val,
                            capacity=seg_mwh,
                            kind="export_grid",
                            band_index=-1,
                            cable_seg_index=k,
                            cable_eta=eta_k,
                        )
                    )
        net_h2_margin = h2_price - el_var_om_eur_per_kg
        if net_h2_margin > 0.0:
            for b_idx, (cap_b, sec_b) in enumerate(
                zip(el_band_caps_mwh, el_band_secs_mwh_per_kg, strict=True)
            ):
                if cap_b > _EPS_WIDTH:
                    val = net_h2_margin / sec_b
                    if val > 0.0:
                        sinks.append(
                            _SinkSpec(
                                marginal_value=val,
                                capacity=cap_b,
                                kind="offshore_el",
                                band_index=b_idx,
                                cable_seg_index=-1,
                                cable_eta=1.0,
                            )
                        )
        sinks.sort(key=lambda s: s.marginal_value, reverse=True)
        return sinks

    # Onshore electrolysis: all exported energy crosses the subsea cable first,
    # and delivered onshore energy is routed to the highest-value onshore sink
    # (onshore electrolyser bands or onshore spot grid).
    if seg_mwh <= _EPS_WIDTH:
        return sinks

    grid_val = max(0.0, spot_price)
    net_h2_margin = h2_price - el_var_om_eur_per_kg

    # Onshore delivered-energy tiers in descending order of onshore value
    onshore_tiers: list[tuple[float, float, str, int]] = []
    if net_h2_margin > 0.0:
        for b_idx, (cap_b, sec_b) in enumerate(
            zip(el_band_caps_mwh, el_band_secs_mwh_per_kg, strict=True)
        ):
            if cap_b > _EPS_WIDTH:
                el_val = net_h2_margin / sec_b
                if el_val > grid_val:
                    onshore_tiers.append((el_val, cap_b, "onshore_el", b_idx))
    onshore_tiers.sort(key=lambda item: item[0], reverse=True)
    if grid_val > 0.0:
        onshore_tiers.append((grid_val, math.inf, "onshore_grid", -1))

    if not onshore_tiers:
        return sinks

    tier_idx = 0
    tier_rem_del = onshore_tiers[0][1]

    for k, eta_k in enumerate(cable_spec.pwl_efficiencies):
        if eta_k <= _EPS_ZERO:
            break
        seg_rem_send = seg_mwh
        while seg_rem_send > _EPS_WIDTH and tier_idx < len(onshore_tiers):
            t_val, _, t_kind, t_band = onshore_tiers[tier_idx]
            send_val = eta_k * t_val - export_var_cost
            if send_val <= 0.0:
                # Subsequent tiers have <= t_val and subsequent segments have <= eta_k
                return sinks
            if math.isinf(tier_rem_del):
                take_send = seg_rem_send
                seg_rem_send = 0.0
            else:
                max_send_for_tier = tier_rem_del / eta_k
                if max_send_for_tier <= seg_rem_send:
                    take_send = max_send_for_tier
                    seg_rem_send -= take_send
                    tier_idx += 1
                    tier_rem_del = (
                        onshore_tiers[tier_idx][1]
                        if tier_idx < len(onshore_tiers)
                        else 0.0
                    )
                else:
                    take_send = seg_rem_send
                    tier_rem_del -= take_send * eta_k
                    seg_rem_send = 0.0
            if take_send > _EPS_WIDTH:
                sinks.append(
                    _SinkSpec(
                        marginal_value=send_val,
                        capacity=take_send,
                        kind=t_kind,
                        band_index=t_band,
                        cable_seg_index=k,
                        cable_eta=eta_k,
                    )
                )

    return sinks


def _compute_wind_only_direct_export_baseline(
    *,
    wind_power_mw: Sequence[float],
    dt_hours: Sequence[float],
    spot_prices: Sequence[float],
    cable_specs: Sequence[_CableStepSpec],
    export_var_cost: float,
    include_no_load_cost: bool,
) -> dict[str, Any]:
    """Compute apples-to-apples wind-only direct export baseline on identical PWL cable."""
    n_steps = len(wind_power_mw)
    sent_series: list[float] = []
    del_series: list[float] = []
    curt_series: list[float] = []
    var_loss_series: list[float] = []
    no_load_loss_series: list[float] = []

    elec_rev_parts: list[float] = []
    no_load_cost_parts: list[float] = []
    var_cost_parts: list[float] = []
    cap_mwh_parts: list[float] = []
    gen_mwh_parts: list[float] = []

    for t in range(n_steps):
        dt = dt_hours[t]
        sp = cable_specs[t]
        g_wind = wind_power_mw[t] * dt
        gen_mwh_parts.append(g_wind)
        cap_mwh_parts.append(sp.p_effective_max_mw * dt)

        seg_mwh = sp.pwl_segment_mw * dt
        rem = g_wind
        sent_parts_t: list[float] = []
        del_parts_t: list[float] = []
        if seg_mwh > _EPS_WIDTH:
            for eta_k in sp.pwl_efficiencies:
                if rem <= 0.0:
                    break
                if spot_prices[t] * eta_k - export_var_cost <= 0.0:
                    break
                take = min(rem, seg_mwh)
                sent_parts_t.append(take)
                del_parts_t.append(take * eta_k)
                rem -= take

        sent_t = math.fsum(sent_parts_t)
        del_t = math.fsum(del_parts_t)
        curt_t = max(0.0, g_wind - sent_t)
        var_loss_t = max(0.0, sent_t - del_t)
        no_load_t = sp.a0_no_load_mw * dt

        sent_series.append(sent_t)
        del_series.append(del_t)
        curt_series.append(curt_t)
        var_loss_series.append(var_loss_t)
        no_load_loss_series.append(no_load_t)

        elec_rev_parts.append(spot_prices[t] * del_t)
        var_cost_parts.append(export_var_cost * sent_t)
        if include_no_load_cost:
            no_load_cost_parts.append(spot_prices[t] * no_load_t)

    total_sent = math.fsum(sent_series)
    total_del = math.fsum(del_series)
    total_curt = math.fsum(curt_series)
    total_var_loss = math.fsum(var_loss_series)
    total_no_load = math.fsum(no_load_loss_series)
    total_cap = math.fsum(cap_mwh_parts)
    total_gen = math.fsum(gen_mwh_parts)

    gross_elec_rev = math.fsum(elec_rev_parts)
    no_load_cost = math.fsum(no_load_cost_parts)
    export_var_cost_eur = math.fsum(var_cost_parts)
    net_rev = gross_elec_rev - no_load_cost - export_var_cost_eur

    return {
        "export_sent_mwh": sent_series,
        "export_delivered_mwh": del_series,
        "curtailed_mwh": curt_series,
        "variable_loss_mwh": var_loss_series,
        "no_load_loss_mwh": no_load_loss_series,
        "total_generation_mwh": total_gen,
        "total_export_sent_mwh": total_sent,
        "total_export_delivered_mwh": total_del,
        "total_curtailed_mwh": total_curt,
        "curtailment_rate_pct": (
            100.0 * total_curt / total_gen if total_gen > 0.0 else 0.0
        ),
        "total_variable_loss_mwh": total_var_loss,
        "total_no_load_loss_mwh": total_no_load,
        "total_cable_loss_mwh": total_var_loss + total_no_load,
        "cable_load_factor": total_sent / total_cap if total_cap > 0.0 else 0.0,
        "gross_electricity_revenue_eur": gross_elec_rev,
        "cable_no_load_cost_eur": no_load_cost,
        "export_variable_cost_eur": export_var_cost_eur,
        "net_revenue_eur": net_rev,
    }


def optimize_offshore_hybrid_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact hybrid offshore power-vs-hydrogen + BESS dispatch via Slope Trick DP.

    Required keys in `params`:
    - `generation_mw`: sequence of available offshore hybrid generation [MW] (>= 0)
    - `spot_price_eur_per_mwh`: sequence of onshore day-ahead/MTU spot prices [EUR/MWh]
    - `cable`: mapping of subsea export cable parameters (`technology` in {"hvac", "hvdc_vsc"}, ...)

    Optional keys in `params`:
    - `dt_hours`: scalar or sequence of timestep durations [h] (default 1.0, > 0)
    - `export_var_cost_eur_per_mwh`: variable wheeling/export fee per MWh sent >= 0 (default 0.0)
    - `include_cable_no_load_cost`: bool, deduct spot_price * a0 * dt (default True)
    - `electrolyser`: mapping with optional keys:
      - `location`: "offshore" (default) or "onshore"
      - `max_power_mw`: rated electrolyser electrical capacity [MW] >= 0 (default 0.0)
      - `nominal_load_fraction`: fraction of max_power_mw in nominal band (0, 1] (default 1.0)
      - `sec_nominal_kwh_per_kg`: nominal SEC [kWh/kg H2] > 0 (default 52.0)
      - `sec_overload_kwh_per_kg`: overload SEC >= sec_nominal (default sec_nominal)
      - `h2_price_eur_per_kg`: scalar or sequence [EUR/kg] (default 4.0)
      - `var_om_eur_per_kg`: variable O&M/water cost [EUR/kg] >= 0 (default 0.20)
    - `bess`: mapping with optional keys:
      - `capacity_mwh`: usable energy capacity [MWh] >= 0 (default 0.0)
      - `min_soc_mwh`: minimum SoC [MWh] in [0, capacity] (default 0.0)
      - `max_soc_mwh`: maximum SoC [MWh] in [min_soc, capacity] (default capacity)
      - `initial_soc_mwh`: initial SoC in [min_soc, max_soc] (default min_soc)
      - `terminal_min_soc_mwh`: terminal lower bound in [min_soc, max_soc] (default min_soc)
      - `terminal_max_soc_mwh`: terminal upper bound in [terminal_min, max_soc] (default max_soc)
      - `max_charge_mw`: max charge power [MW] >= 0 (default 0.0)
      - `max_discharge_mw`: max discharge power [MW] >= 0 (default 0.0)
      - `charge_efficiency`: eta_c in (0, 1] (default 0.95)
      - `discharge_efficiency`: eta_d in (0, 1] (default 0.95)
      - `retention_per_hour`: hourly state retention in [0, 1] (default 1.0; 0.0 supported!)
      - `charge_degradation_eur_per_mwh`: >= 0 (default 0.0)
      - `discharge_degradation_eur_per_mwh`: >= 0 (default 0.0)
    """
    cfg = _require_mapping(params, "params")

    gen_mw = _require_float_sequence(
        cfg.get("generation_mw"), "generation_mw", min_value=0.0
    )
    n_steps = len(gen_mw)
    spot_prices = _require_float_sequence(
        cfg.get("spot_price_eur_per_mwh"),
        "spot_price_eur_per_mwh",
        expected_len=n_steps,
    )
    dt_hours = _broadcast_float_series(
        cfg.get("dt_hours"),
        "dt_hours",
        n_steps,
        default=1.0,
        min_value=0.0,
        strict_min=True,
    )
    export_var_cost = _require_finite_float(
        cfg.get("export_var_cost_eur_per_mwh", 0.0),
        "export_var_cost_eur_per_mwh",
        min_value=0.0,
    )
    include_no_load_cost = _require_bool(
        cfg.get("include_cable_no_load_cost", True), "include_cable_no_load_cost"
    )

    cable_cfg = _require_mapping(cfg.get("cable"), "cable")
    cable_tech, pwl_segments, cable_specs = _build_cable_specs(cable_cfg, n_steps)

    # Electrolyser configuration
    el_raw = cfg.get("electrolyser")
    el_cfg: Mapping[str, Any] = (
        {} if el_raw is None else _require_mapping(el_raw, "electrolyser")
    )
    el_location = _require_str_choice(
        el_cfg.get("location", "offshore"),
        "electrolyser.location",
        _VALID_EL_LOCATIONS,
    )
    el_max_mw = _require_finite_float(
        el_cfg.get("max_power_mw", 0.0), "electrolyser.max_power_mw", min_value=0.0
    )
    el_nom_frac = _require_finite_float(
        el_cfg.get("nominal_load_fraction", 1.0),
        "electrolyser.nominal_load_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    el_sec_nom_kwh = _require_finite_float(
        el_cfg.get("sec_nominal_kwh_per_kg", 52.0),
        "electrolyser.sec_nominal_kwh_per_kg",
        min_value=H2_LHV_KWH_PER_KG,
    )
    el_sec_ov_kwh = _require_finite_float(
        el_cfg.get("sec_overload_kwh_per_kg", el_sec_nom_kwh),
        "electrolyser.sec_overload_kwh_per_kg",
        min_value=el_sec_nom_kwh,
    )
    h2_prices = _broadcast_float_series(
        el_cfg.get("h2_price_eur_per_kg"),
        "electrolyser.h2_price_eur_per_kg",
        n_steps,
        default=4.0,
    )
    el_var_om = _require_finite_float(
        el_cfg.get("var_om_eur_per_kg", 0.20),
        "electrolyser.var_om_eur_per_kg",
        min_value=0.0,
    )

    # BESS configuration
    bess_raw = cfg.get("bess")
    bess_cfg: Mapping[str, Any] = (
        {} if bess_raw is None else _require_mapping(bess_raw, "bess")
    )
    bess_cap = _require_finite_float(
        bess_cfg.get("capacity_mwh", 0.0), "bess.capacity_mwh", min_value=0.0
    )
    s_min = _require_finite_float(
        bess_cfg.get("min_soc_mwh", 0.0),
        "bess.min_soc_mwh",
        min_value=0.0,
        max_value=bess_cap,
    )
    s_max = _require_finite_float(
        bess_cfg.get("max_soc_mwh", bess_cap),
        "bess.max_soc_mwh",
        min_value=s_min,
        max_value=bess_cap,
    )
    s_init = _require_finite_float(
        bess_cfg.get("initial_soc_mwh", s_min),
        "bess.initial_soc_mwh",
        min_value=s_min,
        max_value=s_max,
    )
    s_term_min = _require_finite_float(
        bess_cfg.get("terminal_min_soc_mwh", s_min),
        "bess.terminal_min_soc_mwh",
        min_value=s_min,
        max_value=s_max,
    )
    s_term_max = _require_finite_float(
        bess_cfg.get("terminal_max_soc_mwh", s_max),
        "bess.terminal_max_soc_mwh",
        min_value=s_term_min,
        max_value=s_max,
    )
    p_chg_max = _require_finite_float(
        bess_cfg.get("max_charge_mw", 0.0), "bess.max_charge_mw", min_value=0.0
    )
    p_dis_max = _require_finite_float(
        bess_cfg.get("max_discharge_mw", 0.0), "bess.max_discharge_mw", min_value=0.0
    )
    eta_chg = _require_finite_float(
        bess_cfg.get("charge_efficiency", 0.95),
        "bess.charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_dis = _require_finite_float(
        bess_cfg.get("discharge_efficiency", 0.95),
        "bess.discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    retention_series = _broadcast_float_series(
        bess_cfg.get("retention_per_hour"),
        "bess.retention_per_hour",
        n_steps,
        default=1.0,
        min_value=0.0,
        max_value=1.0,
    )
    deg_chg = _require_finite_float(
        bess_cfg.get("charge_degradation_eur_per_mwh", 0.0),
        "bess.charge_degradation_eur_per_mwh",
        min_value=0.0,
    )
    deg_dis = _require_finite_float(
        bess_cfg.get("discharge_degradation_eur_per_mwh", 0.0),
        "bess.discharge_degradation_eur_per_mwh",
        min_value=0.0,
    )

    sec_nom_mwh_per_kg = el_sec_nom_kwh / 1_000.0
    sec_ov_mwh_per_kg = el_sec_ov_kwh / 1_000.0
    el_band_secs = (
        (sec_nom_mwh_per_kg,)
        if el_nom_frac >= 1.0 - _EPS_ZERO
        else (sec_nom_mwh_per_kg, sec_ov_mwh_per_kg)
    )

    # Precompute per-step sinks and exact convex PWL stage costs g_t(Delta_t)
    step_sinks: list[list[_SinkSpec]] = []
    gammas: list[float] = []
    delta_mins: list[float] = []
    delta_maxs: list[float] = []
    stage_segments: list[list[_StageSegment]] = []
    tie_prefer_high: list[bool] = []
    gen_mwh_list: list[float] = []

    for t in range(n_steps):
        dt = dt_hours[t]
        g_t = gen_mw[t] * dt
        gen_mwh_list.append(g_t)
        ret_t = retention_series[t]
        gamma_t = 0.0 if ret_t == 0.0 else ret_t**dt
        gammas.append(gamma_t)

        if el_nom_frac >= 1.0 - _EPS_ZERO:
            band_caps: tuple[float, ...] = (el_max_mw * dt,)
        else:
            band_caps = (
                el_max_mw * el_nom_frac * dt,
                el_max_mw * (1.0 - el_nom_frac) * dt,
            )

        sinks_t = _build_electrical_step_sinks(
            cable_spec=cable_specs[t],
            dt_h=dt,
            spot_price=spot_prices[t],
            export_var_cost=export_var_cost,
            electrolyser_location=el_location,
            el_band_caps_mwh=band_caps,
            el_band_secs_mwh_per_kg=el_band_secs,
            h2_price=h2_prices[t],
            el_var_om_eur_per_kg=el_var_om,
        )
        step_sinks.append(sinks_t)

        d_min_t, d_max_t, segs_t = _build_storage_stage_segments(
            available_base=g_t,
            sinks=sinks_t,
            u_chg_max=p_chg_max * dt,
            u_dis_max=p_dis_max * dt,
            eta_chg=eta_chg,
            eta_dis=eta_dis,
            deg_chg=deg_chg,
            deg_dis=deg_dis,
        )
        delta_mins.append(d_min_t)
        delta_maxs.append(d_max_t)
        stage_segments.append(segs_t)
        tie_prefer_high.append(spot_prices[t] < 0.0)

    # Solve exact 1D convex PWL Bellman DP
    sol = _solve_pwl_storage_slope_trick(
        s_init=s_init,
        s_min=s_min,
        s_max=s_max,
        s_term_min=s_term_min,
        s_term_max=s_term_max,
        gammas=gammas,
        delta_mins=delta_mins,
        delta_maxs=delta_maxs,
        stage_segments=stage_segments,
        tie_prefer_high=tie_prefer_high,
    )

    # Reconstruct exact per-step primal flows & financial components
    bess_chg_mwh: list[float] = []
    bess_dis_mwh: list[float] = []
    export_sent_mwh: list[float] = []
    export_delivered_mwh: list[float] = []
    grid_sold_mwh: list[float] = []
    el_mwh: list[float] = []
    el_nom_mwh: list[float] = []
    el_ov_mwh: list[float] = []
    h2_prod_kg: list[float] = []
    curtailed_mwh: list[float] = []
    var_loss_mwh: list[float] = []
    no_load_loss_mwh: list[float] = []

    elec_rev_parts: list[float] = []
    no_load_cost_parts: list[float] = []
    export_var_cost_parts: list[float] = []
    h2_gross_rev_parts: list[float] = []
    el_var_om_parts: list[float] = []
    bess_deg_parts: list[float] = []
    cap_mwh_parts: list[float] = []
    el_cap_mwh_parts: list[float] = []
    cont_del_mwh_parts: list[float] = []
    neg_price_hours_parts: list[float] = []
    neg_price_h2_mwh_parts: list[float] = []
    neg_price_bess_chg_parts: list[float] = []

    for t in range(n_steps):
        dt = dt_hours[t]
        sp = cable_specs[t]
        g_t = gen_mwh_list[t]
        delta_t = sol.delta[t]

        if delta_t >= 0.0:
            chg_t = delta_t / eta_chg
            dis_t = 0.0
        else:
            chg_t = 0.0
            dis_t = (-delta_t) * eta_dis

        avail_t = max(0.0, g_t + dis_t - chg_t)
        rem_a = avail_t

        sent_parts_t: list[float] = []
        del_parts_t: list[float] = []
        grid_parts_t: list[float] = []
        el_nom_parts_t: list[float] = []
        el_ov_parts_t: list[float] = []
        h2_parts_t: list[float] = []

        for sink in step_sinks[t]:
            if rem_a <= _EPS_WIDTH:
                break
            take = min(rem_a, sink.capacity)
            rem_a -= take
            if sink.kind == "export_grid":
                sent_parts_t.append(take)
                del_e = take * sink.cable_eta
                del_parts_t.append(del_e)
                grid_parts_t.append(del_e)
            elif sink.kind == "offshore_el":
                if sink.band_index == 0:
                    el_nom_parts_t.append(take)
                    h2_parts_t.append(take / sec_nom_mwh_per_kg)
                else:
                    el_ov_parts_t.append(take)
                    h2_parts_t.append(take / sec_ov_mwh_per_kg)
            elif sink.kind == "onshore_grid":
                sent_parts_t.append(take)
                del_e = take * sink.cable_eta
                del_parts_t.append(del_e)
                grid_parts_t.append(del_e)
            elif sink.kind == "onshore_el":
                sent_parts_t.append(take)
                del_e = take * sink.cable_eta
                del_parts_t.append(del_e)
                if sink.band_index == 0:
                    el_nom_parts_t.append(del_e)
                    h2_parts_t.append(del_e / sec_nom_mwh_per_kg)
                else:
                    el_ov_parts_t.append(del_e)
                    h2_parts_t.append(del_e / sec_ov_mwh_per_kg)

        sent_t = math.fsum(sent_parts_t)
        del_t = math.fsum(del_parts_t)
        grid_t = math.fsum(grid_parts_t)
        el_nom_t = math.fsum(el_nom_parts_t)
        el_ov_t = math.fsum(el_ov_parts_t)
        el_t = el_nom_t + el_ov_t
        h2_t = math.fsum(h2_parts_t)
        curt_t = max(0.0, rem_a)
        var_loss_t = max(0.0, sent_t - del_t)
        no_load_t = sp.a0_no_load_mw * dt

        bess_chg_mwh.append(chg_t)
        bess_dis_mwh.append(dis_t)
        export_sent_mwh.append(sent_t)
        export_delivered_mwh.append(del_t)
        grid_sold_mwh.append(grid_t)
        el_mwh.append(el_t)
        el_nom_mwh.append(el_nom_t)
        el_ov_mwh.append(el_ov_t)
        h2_prod_kg.append(h2_t)
        curtailed_mwh.append(curt_t)
        var_loss_mwh.append(var_loss_t)
        no_load_loss_mwh.append(no_load_t)

        elec_rev_parts.append(spot_prices[t] * grid_t)
        if include_no_load_cost:
            no_load_cost_parts.append(spot_prices[t] * no_load_t)
        export_var_cost_parts.append(export_var_cost * sent_t)
        h2_gross_rev_parts.append(h2_prices[t] * h2_t)
        el_var_om_parts.append(el_var_om * h2_t)
        bess_deg_parts.append(deg_chg * chg_t + deg_dis * dis_t)

        cap_mwh_parts.append(sp.p_effective_max_mw * dt)
        el_cap_mwh_parts.append(el_max_mw * dt)
        p_sent_t = sent_t / dt
        cont_del_mw_t = max(
            0.0,
            p_sent_t - sp.a1_linear * p_sent_t - sp.a2_quad_per_mw * (p_sent_t**2),
        )
        cont_del_mwh_parts.append(cont_del_mw_t * dt)

        if spot_prices[t] < 0.0:
            neg_price_hours_parts.append(dt)
            neg_price_h2_mwh_parts.append(el_t)
            neg_price_bess_chg_parts.append(chg_t)

    total_gen = math.fsum(gen_mwh_list)
    total_sent = math.fsum(export_sent_mwh)
    total_del = math.fsum(export_delivered_mwh)
    total_grid = math.fsum(grid_sold_mwh)
    total_el = math.fsum(el_mwh)
    total_h2_kg = math.fsum(h2_prod_kg)
    total_curt = math.fsum(curtailed_mwh)
    total_var_loss = math.fsum(var_loss_mwh)
    total_no_load = math.fsum(no_load_loss_mwh)
    total_chg = math.fsum(bess_chg_mwh)
    total_dis = math.fsum(bess_dis_mwh)
    total_cap = math.fsum(cap_mwh_parts)
    total_el_cap = math.fsum(el_cap_mwh_parts)
    total_cont_del = math.fsum(cont_del_mwh_parts)

    gross_elec_rev = math.fsum(elec_rev_parts)
    cable_no_load_cost = math.fsum(no_load_cost_parts)
    export_var_cost_total = math.fsum(export_var_cost_parts)
    gross_h2_rev = math.fsum(h2_gross_rev_parts)
    el_var_om_total = math.fsum(el_var_om_parts)
    bess_deg_total = math.fsum(bess_deg_parts)

    net_dispatch_rev = (
        gross_elec_rev
        - cable_no_load_cost
        - export_var_cost_total
        + gross_h2_rev
        - el_var_om_total
        - bess_deg_total
    )

    # Check whether passive idle BESS trajectory satisfies all BESS bounds
    idle_s = s_init
    idle_feasible = (s_min - _EPS_FEAS) <= idle_s <= (s_max + _EPS_FEAS)
    for g_step in gammas:
        idle_s = g_step * idle_s
        if not ((s_min - _EPS_FEAS) <= idle_s <= (s_max + _EPS_FEAS)):
            idle_feasible = False
            break
    if not ((s_term_min - _EPS_FEAS) <= idle_s <= (s_term_max + _EPS_FEAS)):
        idle_feasible = False

    return {
        "n_steps": n_steps,
        "total_hours": math.fsum(dt_hours),
        "cable_technology": cable_tech,
        "export_pwl_segments": pwl_segments,
        "electrolyser_location": el_location,
        "bess_soc_mwh": sol.soc,
        "bess_charge_mwh": bess_chg_mwh,
        "bess_discharge_mwh": bess_dis_mwh,
        "bess_shadow_prices_eur_per_mwh": sol.shadow_prices,
        "export_sent_mwh": export_sent_mwh,
        "export_delivered_mwh": export_delivered_mwh,
        "grid_sold_mwh": grid_sold_mwh,
        "electrolyser_mwh": el_mwh,
        "electrolyser_nominal_mwh": el_nom_mwh,
        "electrolyser_overload_mwh": el_ov_mwh,
        "h2_production_kg": h2_prod_kg,
        "curtailed_mwh": curtailed_mwh,
        "export_variable_loss_mwh": var_loss_mwh,
        "export_no_load_loss_mwh": no_load_loss_mwh,
        "total_generation_mwh": total_gen,
        "total_export_sent_mwh": total_sent,
        "total_export_delivered_mwh": total_del,
        "total_grid_sold_mwh": total_grid,
        "total_electrolyser_mwh": total_el,
        "total_h2_production_kg": total_h2_kg,
        "total_h2_production_tonnes": total_h2_kg / 1_000.0,
        "total_curtailed_mwh": total_curt,
        "curtailment_rate_pct": (
            100.0 * total_curt / total_gen if total_gen > 0.0 else 0.0
        ),
        "total_export_variable_loss_mwh": total_var_loss,
        "total_export_no_load_loss_mwh": total_no_load,
        "total_cable_loss_mwh": total_var_loss + total_no_load,
        "pwl_vs_continuous_loss_diff_mwh": total_cont_del - total_del,
        "total_bess_charge_mwh": total_chg,
        "total_bess_discharge_mwh": total_dis,
        "bess_equivalent_full_cycles": (
            0.5 * (total_chg + total_dis) / bess_cap if bess_cap > 0.0 else 0.0
        ),
        "cable_load_factor": total_sent / total_cap if total_cap > 0.0 else 0.0,
        "electrolyser_load_factor": (
            total_el / total_el_cap if total_el_cap > 0.0 else 0.0
        ),
        "effective_sec_kwh_per_kg": (
            1_000.0 * total_el / total_h2_kg if total_h2_kg > 0.0 else None
        ),
        "negative_price_hours": math.fsum(neg_price_hours_parts),
        "negative_price_electrolyser_mwh": math.fsum(neg_price_h2_mwh_parts),
        "negative_price_bess_charge_mwh": math.fsum(neg_price_bess_chg_parts),
        "gross_electricity_revenue_eur": gross_elec_rev,
        "cable_no_load_cost_eur": cable_no_load_cost,
        "export_variable_cost_eur": export_var_cost_total,
        "gross_h2_revenue_eur": gross_h2_rev,
        "electrolyser_var_om_eur": el_var_om_total,
        "bess_degradation_cost_eur": bess_deg_total,
        "net_dispatch_revenue_eur": net_dispatch_rev,
        "bess_idle_trajectory_feasible": idle_feasible,
    }


# ---------------------------------------------------------------------------
# Subsystem 3B: Exact Hydrogen Buffer Storage & Off-Take Dispatch
# ---------------------------------------------------------------------------


def optimize_h2_buffer_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact H2 buffer tank + pipeline off-take dispatch via Slope Trick DP.

    Required keys in `params`:
    - `h2_inflow_kg`: sequence of produced H2 arriving from electrolyser [kg] (>= 0)
    - `h2_offtake_price_eur_per_kg`: scalar or sequence of off-take prices [EUR/kg]

    Optional keys in `params`:
    - `dt_hours`: scalar or sequence of timestep durations [h] (default 1.0, > 0)
    - `h2_offtake_demand_kg`: scalar or sequence of firm off-take demand [kg] >= 0 (default 0.0)
    - `shortfall_penalty_eur_per_kg`: penalty on unmet firm demand >= 0 (default 0.0)
    - `max_offtake_kg_per_h`: optional pipeline/off-take rate cap [kg/h] >= 0 (default None = unlimited)
    - `capacity_kg`: buffer tank capacity [kg] >= 0 (default 0.0)
    - `min_inventory_kg`: min tank inventory in [0, capacity] (default 0.0)
    - `max_inventory_kg`: max tank inventory in [min, capacity] (default capacity)
    - `initial_inventory_kg`: initial inventory in [min, max] (default min)
    - `terminal_min_inventory_kg`: terminal lower bound in [min, max] (default min)
    - `terminal_max_inventory_kg`: terminal upper bound in [terminal_min, max] (default max)
    - `max_injection_kg_per_h`: max compressor injection rate [kg/h] >= 0 (default 0.0)
    - `max_withdrawal_kg_per_h`: max tank withdrawal rate [kg/h] >= 0 (default 0.0)
    - `injection_efficiency`: eta_c in (0, 1] (default 0.99)
    - `withdrawal_efficiency`: eta_d in (0, 1] (default 0.99)
    - `retention_per_hour`: hourly retention (1 - boil-off) in [0, 1] (default 1.0; 0.0 supported!)
    - `compression_cost_eur_per_kg`: injection/compression variable cost >= 0 (default 0.0)
    - `withdrawal_cost_eur_per_kg`: withdrawal variable cost >= 0 (default 0.0)
    """
    cfg = _require_mapping(params, "params")

    inflow_kg = _require_float_sequence(
        cfg.get("h2_inflow_kg"), "h2_inflow_kg", min_value=0.0
    )
    n_steps = len(inflow_kg)
    dt_hours = _broadcast_float_series(
        cfg.get("dt_hours"),
        "dt_hours",
        n_steps,
        default=1.0,
        min_value=0.0,
        strict_min=True,
    )
    offtake_prices = _broadcast_float_series(
        cfg.get("h2_offtake_price_eur_per_kg"),
        "h2_offtake_price_eur_per_kg",
        n_steps,
    )
    firm_demand_kg = _broadcast_float_series(
        cfg.get("h2_offtake_demand_kg"),
        "h2_offtake_demand_kg",
        n_steps,
        default=0.0,
        min_value=0.0,
    )
    shortfall_penalty = _require_finite_float(
        cfg.get("shortfall_penalty_eur_per_kg", 0.0),
        "shortfall_penalty_eur_per_kg",
        min_value=0.0,
    )
    offtake_cap_raw = cfg.get("max_offtake_kg_per_h")
    offtake_cap_rate: list[float] | None = (
        None
        if offtake_cap_raw is None
        else _broadcast_float_series(
            offtake_cap_raw, "max_offtake_kg_per_h", n_steps, min_value=0.0
        )
    )

    cap_kg = _require_finite_float(
        cfg.get("capacity_kg", 0.0), "capacity_kg", min_value=0.0
    )
    h_min = _require_finite_float(
        cfg.get("min_inventory_kg", 0.0),
        "min_inventory_kg",
        min_value=0.0,
        max_value=cap_kg,
    )
    h_max = _require_finite_float(
        cfg.get("max_inventory_kg", cap_kg),
        "max_inventory_kg",
        min_value=h_min,
        max_value=cap_kg,
    )
    h_init = _require_finite_float(
        cfg.get("initial_inventory_kg", h_min),
        "initial_inventory_kg",
        min_value=h_min,
        max_value=h_max,
    )
    h_term_min = _require_finite_float(
        cfg.get("terminal_min_inventory_kg", h_min),
        "terminal_min_inventory_kg",
        min_value=h_min,
        max_value=h_max,
    )
    h_term_max = _require_finite_float(
        cfg.get("terminal_max_inventory_kg", h_max),
        "terminal_max_inventory_kg",
        min_value=h_term_min,
        max_value=h_max,
    )
    inj_rate = _require_finite_float(
        cfg.get("max_injection_kg_per_h", 0.0), "max_injection_kg_per_h", min_value=0.0
    )
    wdr_rate = _require_finite_float(
        cfg.get("max_withdrawal_kg_per_h", 0.0),
        "max_withdrawal_kg_per_h",
        min_value=0.0,
    )
    eta_inj = _require_finite_float(
        cfg.get("injection_efficiency", 0.99),
        "injection_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_wdr = _require_finite_float(
        cfg.get("withdrawal_efficiency", 0.99),
        "withdrawal_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    retention_series = _broadcast_float_series(
        cfg.get("retention_per_hour"),
        "retention_per_hour",
        n_steps,
        default=1.0,
        min_value=0.0,
        max_value=1.0,
    )
    comp_cost = _require_finite_float(
        cfg.get("compression_cost_eur_per_kg", 0.0),
        "compression_cost_eur_per_kg",
        min_value=0.0,
    )
    wdr_cost = _require_finite_float(
        cfg.get("withdrawal_cost_eur_per_kg", 0.0),
        "withdrawal_cost_eur_per_kg",
        min_value=0.0,
    )

    step_sinks: list[list[_SinkSpec]] = []
    gammas: list[float] = []
    delta_mins: list[float] = []
    delta_maxs: list[float] = []
    stage_segments: list[list[_StageSegment]] = []
    tie_prefer_high: list[bool] = []

    for t in range(n_steps):
        dt = dt_hours[t]
        ret_t = retention_series[t]
        gammas.append(0.0 if ret_t == 0.0 else ret_t**dt)

        q_cap = math.inf if offtake_cap_rate is None else offtake_cap_rate[t] * dt
        d_firm = firm_demand_kg[t]
        p_off = offtake_prices[t]

        sinks_t: list[_SinkSpec] = []
        firm_servable = min(d_firm, q_cap)
        if firm_servable > _EPS_WIDTH:
            val_firm = p_off + shortfall_penalty
            if val_firm > 0.0:
                sinks_t.append(
                    _SinkSpec(
                        marginal_value=val_firm,
                        capacity=firm_servable,
                        kind="firm_offtake",
                        band_index=0,
                        cable_seg_index=-1,
                        cable_eta=1.0,
                    )
                )
        merchant_cap = (
            math.inf if math.isinf(q_cap) else max(0.0, q_cap - firm_servable)
        )
        if merchant_cap > _EPS_WIDTH and p_off > 0.0:
            sinks_t.append(
                _SinkSpec(
                    marginal_value=p_off,
                    capacity=merchant_cap,
                    kind="merchant_offtake",
                    band_index=1,
                    cable_seg_index=-1,
                    cable_eta=1.0,
                )
            )
        step_sinks.append(sinks_t)

        d_min_t, d_max_t, segs_t = _build_storage_stage_segments(
            available_base=inflow_kg[t],
            sinks=sinks_t,
            u_chg_max=inj_rate * dt,
            u_dis_max=wdr_rate * dt,
            eta_chg=eta_inj,
            eta_dis=eta_wdr,
            deg_chg=comp_cost,
            deg_dis=wdr_cost,
        )
        delta_mins.append(d_min_t)
        delta_maxs.append(d_max_t)
        stage_segments.append(segs_t)
        tie_prefer_high.append(p_off <= 0.0)

    sol = _solve_pwl_storage_slope_trick(
        s_init=h_init,
        s_min=h_min,
        s_max=h_max,
        s_term_min=h_term_min,
        s_term_max=h_term_max,
        gammas=gammas,
        delta_mins=delta_mins,
        delta_maxs=delta_maxs,
        stage_segments=stage_segments,
        tie_prefer_high=tie_prefer_high,
    )

    inj_kg: list[float] = []
    wdr_kg: list[float] = []
    offtake_sold_kg: list[float] = []
    firm_served_kg: list[float] = []
    shortfall_kg: list[float] = []
    vented_kg: list[float] = []

    offtake_rev_parts: list[float] = []
    shortfall_cost_parts: list[float] = []
    buffer_op_cost_parts: list[float] = []
    direct_sale_rev_parts: list[float] = []

    for t in range(n_steps):
        delta_t = sol.delta[t]
        if delta_t >= 0.0:
            m_in = delta_t / eta_inj
            m_out = 0.0
        else:
            m_in = 0.0
            m_out = (-delta_t) * eta_wdr

        avail = max(0.0, inflow_kg[t] + m_out - m_in)
        rem = avail
        firm_s = 0.0
        merch_s = 0.0
        for sink in step_sinks[t]:
            if rem <= _EPS_WIDTH:
                break
            take = min(rem, sink.capacity)
            rem -= take
            if sink.kind == "firm_offtake":
                firm_s += take
            else:
                merch_s += take

        sold = firm_s + merch_s
        short = max(0.0, firm_demand_kg[t] - firm_s)
        vent = max(0.0, rem)

        inj_kg.append(m_in)
        wdr_kg.append(m_out)
        offtake_sold_kg.append(sold)
        firm_served_kg.append(firm_s)
        shortfall_kg.append(short)
        vented_kg.append(vent)

        offtake_rev_parts.append(offtake_prices[t] * sold)
        shortfall_cost_parts.append(shortfall_penalty * short)
        buffer_op_cost_parts.append(comp_cost * m_in + wdr_cost * m_out)

        # Evaluate exact unbuffered direct-sale outcome under the same pipeline
        # cap, firm demand shortfall penalty, and free venting rules.
        rem_d = inflow_kg[t]
        firm_d = 0.0
        merch_d = 0.0
        for sink in step_sinks[t]:
            if rem_d <= _EPS_WIDTH:
                break
            take_d = min(rem_d, sink.capacity)
            rem_d -= take_d
            if sink.kind == "firm_offtake":
                firm_d += take_d
            else:
                merch_d += take_d
        sold_d = firm_d + merch_d
        short_d = max(0.0, firm_demand_kg[t] - firm_d)
        direct_sale_rev_parts.append(
            offtake_prices[t] * sold_d - shortfall_penalty * short_d
        )

    gross_offtake_rev = math.fsum(offtake_rev_parts)
    shortfall_cost_total = math.fsum(shortfall_cost_parts)
    buffer_op_cost_total = math.fsum(buffer_op_cost_parts)
    net_offtake_rev = gross_offtake_rev - shortfall_cost_total - buffer_op_cost_total
    direct_sale_rev = math.fsum(direct_sale_rev_parts)

    idle_h = h_init
    idle_feasible = (h_min - _EPS_FEAS) <= idle_h <= (h_max + _EPS_FEAS)
    for g_step in gammas:
        idle_h = g_step * idle_h
        if not ((h_min - _EPS_FEAS) <= idle_h <= (h_max + _EPS_FEAS)):
            idle_feasible = False
            break
    if not ((h_term_min - _EPS_FEAS) <= idle_h <= (h_term_max + _EPS_FEAS)):
        idle_feasible = False

    return {
        "n_steps": n_steps,
        "h2_inventory_kg": sol.soc,
        "h2_injected_kg": inj_kg,
        "h2_withdrawn_kg": wdr_kg,
        "h2_offtake_sold_kg": offtake_sold_kg,
        "h2_firm_served_kg": firm_served_kg,
        "h2_shortfall_kg": shortfall_kg,
        "h2_vented_kg": vented_kg,
        "h2_shadow_prices_eur_per_kg": sol.shadow_prices,
        "total_inflow_kg": math.fsum(inflow_kg),
        "total_offtake_sold_kg": math.fsum(offtake_sold_kg),
        "total_shortfall_kg": math.fsum(shortfall_kg),
        "total_vented_kg": math.fsum(vented_kg),
        "gross_offtake_revenue_eur": gross_offtake_rev,
        "shortfall_penalty_eur": shortfall_cost_total,
        "buffer_operating_cost_eur": buffer_op_cost_total,
        "net_offtake_revenue_eur": net_offtake_rev,
        "direct_unbuffered_sale_revenue_eur": direct_sale_rev,
        "buffer_uplift_eur": net_offtake_rev - direct_sale_rev,
        "buffer_idle_trajectory_feasible": idle_feasible,
    }


# ---------------------------------------------------------------------------
# Subsystem 4: End-to-End Hybrid Park Evaluation, LCOH, CO2 & Baseline Delta
# ---------------------------------------------------------------------------


def evaluate_offshore_hybrid_park(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate full offshore wind + FPV + subsea cable + BESS + electrolysis park.

    Combines generation physics, subsea HVAC/HVDC-VSC export cable modeling,
    apples-to-apples wind-only direct export baseline, exact Slope Trick hybrid
    dispatch, optional H2 buffer storage dispatch, avoided curtailment, cable
    load-factor uplift, H2 output & LCOH, avoided CO2 (tCO2e), and discounted
    incremental NPV gain (EUR).

    Required keys in `params`:
    - `generation`: mapping accepted by `compute_offshore_hybrid_generation`
    - `cable`: mapping accepted by `evaluate_subsea_export_cable`
    - `spot_price_eur_per_mwh`: sequence of onshore spot prices [EUR/MWh]

    Optional keys in `params`:
    - `dt_hours`: scalar or sequence [h] (default 1.0, > 0; forwarded if not in generation)
    - `export_var_cost_eur_per_mwh`: >= 0 (default 0.0)
    - `include_cable_no_load_cost`: bool (default True)
    - `electrolyser`: mapping for `optimize_offshore_hybrid_dispatch`
    - `bess`: mapping for `optimize_offshore_hybrid_dispatch`
    - `h2_buffer`: optional mapping for `optimize_h2_buffer_dispatch` (inflow & dt_hours
      injected automatically from electrolyser output; `h2_offtake_price_eur_per_kg`
      defaults to `electrolyser.h2_price_eur_per_kg` if omitted)
    - `economics`: optional mapping with keys:
      - `discount_rate`: WACC in [0, 1) (default 0.07)
      - `project_lifetime_years`: int >= 1 (default 25)
      - `fpv_capex_eur`: >= 0 (default 0.0)
      - `bess_capex_eur`: >= 0 (default 0.0)
      - `electrolyser_capex_eur`: >= 0 (default 0.0)
      - `h2_buffer_capex_eur`: >= 0 (default 0.0)
      - `fpv_fixed_om_eur_per_yr`: >= 0 (default 0.0)
      - `bess_fixed_om_eur_per_yr`: >= 0 (default 0.0)
      - `electrolyser_fixed_om_eur_per_yr`: >= 0 (default 0.0)
      - `h2_buffer_fixed_om_eur_per_yr`: >= 0 (default 0.0)
      - `grid_emission_factor_tco2e_per_mwh`: >= 0 (default 0.25)
      - `smr_h2_emission_factor_kg_co2e_per_kg_h2`: >= 0 (default 11.28)
    """
    cfg = _require_mapping(params, "params")

    gen_in = _require_mapping(cfg.get("generation"), "generation")
    cable_in = _require_mapping(cfg.get("cable"), "cable")
    spot_raw = cfg.get("spot_price_eur_per_mwh")

    # Determine horizon length cleanly without mutating caller inputs
    wind_speeds_raw = gen_in.get("wind_speed_m_s")
    wind_speeds = _require_float_sequence(
        wind_speeds_raw, "generation.wind_speed_m_s", min_value=0.0
    )
    n_steps = len(wind_speeds)

    dt_raw = (
        cfg.get("dt_hours")
        if cfg.get("dt_hours") is not None
        else gen_in.get("dt_hours")
    )
    dt_hours = _broadcast_float_series(
        dt_raw, "dt_hours", n_steps, default=1.0, min_value=0.0, strict_min=True
    )
    spot_prices = _require_float_sequence(
        spot_raw, "spot_price_eur_per_mwh", expected_len=n_steps
    )
    export_var_cost = _require_finite_float(
        cfg.get("export_var_cost_eur_per_mwh", 0.0),
        "export_var_cost_eur_per_mwh",
        min_value=0.0,
    )
    include_no_load_cost = _require_bool(
        cfg.get("include_cable_no_load_cost", True), "include_cable_no_load_cost"
    )

    # 1. Subsea export cable specs
    _, _, cable_specs = _build_cable_specs(cable_in, n_steps)
    cable_caps_mw = [sp.p_effective_max_mw for sp in cable_specs]

    # 2. Offshore hybrid generation (wind + floating PV)
    gen_params = dict(gen_in)
    gen_params["dt_hours"] = dt_hours
    if "export_cable_rating_mw" not in gen_params:
        gen_params["export_cable_rating_mw"] = cable_caps_mw
    generation = compute_offshore_hybrid_generation(gen_params)

    # 3. Wind-only direct export baseline on identical PWL cable loss model
    baseline = _compute_wind_only_direct_export_baseline(
        wind_power_mw=generation["wind_power_mw"],
        dt_hours=dt_hours,
        spot_prices=spot_prices,
        cable_specs=cable_specs,
        export_var_cost=export_var_cost,
        include_no_load_cost=include_no_load_cost,
    )

    # 4. Exact hybrid electrical bus + BESS + electrolysis co-optimization
    el_raw = cfg.get("electrolyser")
    bess_raw = cfg.get("bess")
    dispatch_params: dict[str, Any] = {
        "generation_mw": generation["hybrid_power_mw"],
        "spot_price_eur_per_mwh": spot_prices,
        "dt_hours": dt_hours,
        "cable": cable_in,
        "export_var_cost_eur_per_mwh": export_var_cost,
        "include_cable_no_load_cost": include_no_load_cost,
    }
    if el_raw is not None:
        dispatch_params["electrolyser"] = _require_mapping(el_raw, "electrolyser")
    if bess_raw is not None:
        dispatch_params["bess"] = _require_mapping(bess_raw, "bess")
    dispatch = optimize_offshore_hybrid_dispatch(dispatch_params)

    # 5. Subsea export cable summary on dispatched power profile
    dispatched_sent_mw = [
        e / dt for e, dt in zip(dispatch["export_sent_mwh"], dt_hours, strict=True)
    ]
    cable_params = dict(cable_in)
    cable_params["sent_power_mw"] = dispatched_sent_mw
    cable_params["dt_hours"] = dt_hours
    cable_eval = evaluate_subsea_export_cable(cable_params)

    # 6. Optional downstream H2 buffer storage & off-take dispatch
    h2_buf_raw = cfg.get("h2_buffer")
    h2_buffer_dispatch: dict[str, Any] | None = None
    buffer_uplift_eur = 0.0
    buffer_shared_feasible = True
    if h2_buf_raw is not None:
        h2_buf_cfg = _require_mapping(h2_buf_raw, "h2_buffer")
        buf_params = dict(h2_buf_cfg)
        buf_params["h2_inflow_kg"] = dispatch["h2_production_kg"]
        buf_params["dt_hours"] = dt_hours
        if "h2_offtake_price_eur_per_kg" not in buf_params:
            el_map = (
                _require_mapping(el_raw, "electrolyser") if el_raw is not None else {}
            )
            buf_params["h2_offtake_price_eur_per_kg"] = el_map.get(
                "h2_price_eur_per_kg", 4.0
            )
        h2_buffer_dispatch = optimize_h2_buffer_dispatch(buf_params)
        # Reconcile incremental buffer value relative to dispatch's gross_h2_revenue_eur
        buffer_uplift_eur = (
            h2_buffer_dispatch["net_offtake_revenue_eur"]
            - dispatch["gross_h2_revenue_eur"]
        )
        has_forced_demand = (
            h2_buffer_dispatch["total_shortfall_kg"] > _EPS_WIDTH
            or h2_buf_cfg.get("max_offtake_kg_per_h") is not None
        )
        buffer_shared_feasible = (
            bool(h2_buffer_dispatch["buffer_idle_trajectory_feasible"])
            and not has_forced_demand
            and buffer_uplift_eur >= -1e-9
        )

    # 7. Economics, LCOH, avoided CO2, and baseline-delta KPIs
    econ_raw = cfg.get("economics")
    econ_cfg: Mapping[str, Any] = (
        {} if econ_raw is None else _require_mapping(econ_raw, "economics")
    )
    discount_rate = _require_finite_float(
        econ_cfg.get("discount_rate", 0.07),
        "economics.discount_rate",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )
    lifetime_years = _require_int(
        econ_cfg.get("project_lifetime_years", 25),
        "economics.project_lifetime_years",
        min_value=1,
    )
    fpv_capex = _require_finite_float(
        econ_cfg.get("fpv_capex_eur", 0.0), "economics.fpv_capex_eur", min_value=0.0
    )
    bess_capex = _require_finite_float(
        econ_cfg.get("bess_capex_eur", 0.0), "economics.bess_capex_eur", min_value=0.0
    )
    el_capex = _require_finite_float(
        econ_cfg.get("electrolyser_capex_eur", 0.0),
        "economics.electrolyser_capex_eur",
        min_value=0.0,
    )
    h2_buf_capex = _require_finite_float(
        econ_cfg.get("h2_buffer_capex_eur", 0.0),
        "economics.h2_buffer_capex_eur",
        min_value=0.0,
    )
    fpv_fom = _require_finite_float(
        econ_cfg.get("fpv_fixed_om_eur_per_yr", 0.0),
        "economics.fpv_fixed_om_eur_per_yr",
        min_value=0.0,
    )
    bess_fom = _require_finite_float(
        econ_cfg.get("bess_fixed_om_eur_per_yr", 0.0),
        "economics.bess_fixed_om_eur_per_yr",
        min_value=0.0,
    )
    el_fom = _require_finite_float(
        econ_cfg.get("electrolyser_fixed_om_eur_per_yr", 0.0),
        "economics.electrolyser_fixed_om_eur_per_yr",
        min_value=0.0,
    )
    h2_buf_fom = _require_finite_float(
        econ_cfg.get("h2_buffer_fixed_om_eur_per_yr", 0.0),
        "economics.h2_buffer_fixed_om_eur_per_yr",
        min_value=0.0,
    )
    grid_ef = _require_finite_float(
        econ_cfg.get("grid_emission_factor_tco2e_per_mwh", 0.25),
        "economics.grid_emission_factor_tco2e_per_mwh",
        min_value=0.0,
    )
    smr_ef = _require_finite_float(
        econ_cfg.get(
            "smr_h2_emission_factor_kg_co2e_per_kg_h2",
            RFNBO_FOSSIL_COMPARATOR_KG_CO2E_PER_KG_H2,
        ),
        "economics.smr_h2_emission_factor_kg_co2e_per_kg_h2",
        min_value=0.0,
    )

    total_hours = float(dispatch["total_hours"])
    annualization_factor = HOURS_PER_YEAR / total_hours

    baseline_net_rev = float(baseline["net_revenue_eur"])
    hybrid_net_rev = float(dispatch["net_dispatch_revenue_eur"]) + buffer_uplift_eur
    net_revenue_gain_eur = hybrid_net_rev - baseline_net_rev
    annualized_net_revenue_gain_eur = net_revenue_gain_eur * annualization_factor

    incremental_capex_eur = math.fsum((fpv_capex, bess_capex, el_capex, h2_buf_capex))
    incremental_fom_per_yr = math.fsum((fpv_fom, bess_fom, el_fom, h2_buf_fom))
    annuity = _annuity_factor(discount_rate, lifetime_years)
    crf = _capital_recovery_factor(discount_rate, lifetime_years)

    annual_net_cashflow_gain_eur = (
        annualized_net_revenue_gain_eur - incremental_fom_per_yr
    )
    incremental_npv_eur = annual_net_cashflow_gain_eur * annuity - incremental_capex_eur

    # Hydrogen output & LCOH breakdown (use delivered offtake H2 when buffered)
    total_h2_kg = float(dispatch["total_h2_production_kg"])
    delivered_h2_kg = (
        float(h2_buffer_dispatch["total_offtake_sold_kg"])
        if h2_buffer_dispatch is not None
        else total_h2_kg
    )
    annualized_h2_kg_per_yr = total_h2_kg * annualization_factor
    annualized_h2_tonnes_per_yr = annualized_h2_kg_per_yr / 1_000.0
    annualized_delivered_h2_kg_per_yr = delivered_h2_kg * annualization_factor

    # Electricity opportunity cost of electrolyser consumption:
    # - Onshore EL uses already-delivered electricity -> foregone onshore spot price.
    # - Offshore EL only displaces export within unused subsea cable PWL headroom;
    #   excess consumption above cable capacity would be curtailed (0 EUR/MWh).
    el_location = str(dispatch["electrolyser_location"])
    el_opp_cost_parts: list[float] = []
    for t in range(n_steps):
        el_e_t = float(dispatch["electrolyser_mwh"][t])
        if el_e_t <= 0.0:
            continue
        if el_location == "onshore":
            opp_price = max(0.0, spot_prices[t])
            el_opp_cost_parts.append(el_e_t * opp_price)
        else:
            spec_t = cable_specs[t]
            seg_e = spec_t.pwl_segment_mw * dt_hours[t]
            sent_t = float(dispatch["export_sent_mwh"][t])
            rem_el = el_e_t
            if seg_e > _EPS_WIDTH:
                for k, eta_k in enumerate(spec_t.pwl_efficiencies):
                    if rem_el <= _EPS_WIDTH:
                        break
                    seg_lo = k * seg_e
                    seg_hi = (k + 1) * seg_e
                    avail_seg = max(0.0, seg_hi - max(sent_t, seg_lo))
                    if avail_seg <= _EPS_WIDTH:
                        continue
                    take_e = min(rem_el, avail_seg)
                    opp_price = max(0.0, spot_prices[t] * eta_k - export_var_cost)
                    el_opp_cost_parts.append(take_e * opp_price)
                    rem_el -= take_e
    el_opp_cost_horizon_eur = math.fsum(el_opp_cost_parts)
    el_opp_cost_annual_eur = el_opp_cost_horizon_eur * annualization_factor
    el_var_om_annual_eur = (
        float(dispatch["electrolyser_var_om_eur"]) * annualization_factor
    )
    h2_buf_op_annual_eur = (
        float(h2_buffer_dispatch["buffer_operating_cost_eur"]) * annualization_factor
        if h2_buffer_dispatch is not None
        else 0.0
    )
    h2_capex_annual_eur = (el_capex + h2_buf_capex) * crf
    h2_fom_annual_eur = el_fom + h2_buf_fom

    if annualized_delivered_h2_kg_per_yr > 0.0:
        lcoh_capex = h2_capex_annual_eur / annualized_delivered_h2_kg_per_yr
        lcoh_fom = h2_fom_annual_eur / annualized_delivered_h2_kg_per_yr
        lcoh_var_om = (
            el_var_om_annual_eur + h2_buf_op_annual_eur
        ) / annualized_delivered_h2_kg_per_yr
        lcoh_elec_opp = el_opp_cost_annual_eur / annualized_delivered_h2_kg_per_yr
        lcoh_direct: float | None = math.fsum((lcoh_capex, lcoh_fom, lcoh_var_om))
        lcoh_total: float | None = math.fsum(
            (lcoh_capex, lcoh_fom, lcoh_var_om, lcoh_elec_opp)
        )
    else:
        lcoh_capex = 0.0
        lcoh_fom = 0.0
        lcoh_var_om = 0.0
        lcoh_elec_opp = 0.0
        lcoh_direct = None
        lcoh_total = None

    # Curtailment, cable load factor, and avoided CO2 KPIs
    base_curt = float(baseline["total_curtailed_mwh"])
    hyb_curt = float(dispatch["total_curtailed_mwh"])
    avoided_curt_mwh = base_curt - hyb_curt
    avoided_curt_pct = 100.0 * avoided_curt_mwh / base_curt if base_curt > 0.0 else 0.0

    base_lf = float(baseline["cable_load_factor"])
    hyb_lf = float(dispatch["cable_load_factor"])
    lf_uplift_abs = hyb_lf - base_lf
    lf_uplift_rel_pct = 100.0 * lf_uplift_abs / base_lf if base_lf > 0.0 else 0.0

    base_co2_elec = float(baseline["total_export_delivered_mwh"]) * grid_ef
    hyb_co2_elec = float(dispatch["total_grid_sold_mwh"]) * grid_ef
    hyb_co2_h2 = delivered_h2_kg * smr_ef / 1_000.0
    total_avoided_co2_tco2e = hyb_co2_elec + hyb_co2_h2
    avoided_co2_delta_tco2e = total_avoided_co2_tco2e - base_co2_elec

    shared_feasible_bounds = (
        bool(dispatch["bess_idle_trajectory_feasible"]) and buffer_shared_feasible
    )
    baseline_dominance_verified = (
        (hybrid_net_rev >= baseline_net_rev - 1e-9) if shared_feasible_bounds else True
    )

    economics: dict[str, Any] = {
        "total_hours": total_hours,
        "annualization_factor": annualization_factor,
        "discount_rate": discount_rate,
        "project_lifetime_years": lifetime_years,
        "annuity_factor": annuity,
        "capital_recovery_factor": crf,
        "baseline_net_revenue_eur": baseline_net_rev,
        "hybrid_dispatch_net_revenue_eur": float(dispatch["net_dispatch_revenue_eur"]),
        "h2_buffer_uplift_eur": buffer_uplift_eur,
        "hybrid_net_revenue_eur": hybrid_net_rev,
        "net_revenue_gain_eur": net_revenue_gain_eur,
        "annualized_net_revenue_gain_eur": annualized_net_revenue_gain_eur,
        "incremental_capex_eur": incremental_capex_eur,
        "incremental_fixed_om_eur_per_yr": incremental_fom_per_yr,
        "annual_net_cashflow_gain_eur": annual_net_cashflow_gain_eur,
        "incremental_npv_eur": incremental_npv_eur,
        "h2_production_tonnes": total_h2_kg / 1_000.0,
        "annualized_h2_production_tonnes_per_yr": annualized_h2_tonnes_per_yr,
        "lcoh_capex_eur_per_kg": lcoh_capex,
        "lcoh_fixed_om_eur_per_kg": lcoh_fom,
        "lcoh_var_om_eur_per_kg": lcoh_var_om,
        "lcoh_electricity_opportunity_eur_per_kg": lcoh_elec_opp,
        "lcoh_direct_eur_per_kg": lcoh_direct,
        "lcoh_total_eur_per_kg": lcoh_total,
        "baseline_curtailed_mwh": base_curt,
        "hybrid_curtailed_mwh": hyb_curt,
        "avoided_curtailment_mwh": avoided_curt_mwh,
        "avoided_curtailment_pct": avoided_curt_pct,
        "subsea_cable_load_factor_baseline": base_lf,
        "subsea_cable_load_factor_hybrid": hyb_lf,
        "subsea_cable_load_factor_uplift": lf_uplift_abs,
        "subsea_cable_load_factor_uplift_pct": lf_uplift_rel_pct,
        "baseline_avoided_co2_tco2e": base_co2_elec,
        "hybrid_avoided_co2_electricity_tco2e": hyb_co2_elec,
        "hybrid_avoided_co2_h2_tco2e": hyb_co2_h2,
        "hybrid_total_avoided_co2_tco2e": total_avoided_co2_tco2e,
        "avoided_co2_delta_tco2e": avoided_co2_delta_tco2e,
        "shared_feasible_bounds": shared_feasible_bounds,
        "baseline_dominance_verified": baseline_dominance_verified,
    }

    return {
        "generation": generation,
        "cable": cable_eval,
        "baseline": baseline,
        "dispatch": dispatch,
        "h2_buffer_dispatch": h2_buffer_dispatch,
        "economics": economics,
    }
