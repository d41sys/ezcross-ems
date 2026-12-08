"""Industrial drying/kiln moisture kinetics and paper-mill TMP pulp-chest buffer flexibility.

Pure stdlib-only calculation engine (dict in / dict out, zero DB/network/I/O side effects,
``math.fsum`` for all summations) covering three coupled industrial demand-response modules:

1. Paper-Mill Thermo-Mechanical Pulping (TMP) Refiner & Pulp-Chest Buffer Flexibility:
   - Electrical refiner specific energy consumption (MWh_e / adt), min/max load & standby power,
     continuous paper-machine pulp draw (adt/h), pulp-chest storage bounds & retention factor
     ``alpha in [0, 1]``, optional waste-heat steam recovery credit (MWh_th / MWh_e),
     negative/ToU wholesale electricity prices, and free/ranged/fixed terminal chest level.
   - Solved via unconditionally stable Backward Slope Trick DP + Contractive Forward Primal
     Rollout + contractive forward-intersected reachability envelope ``[env_min, env_max]``
     (left-walk right-trim in ``clip_and_scale`` when ``max_raw < 0.5 * total_raw_width``,
     unified decoupled handling for ``alpha == 0.0`` and subnormal ``alpha < 1e-300``).
   - Benchmarked against a constant-tracking (pulp-draw-matching) baseline under identical
     forward-intersected terminal constraints so ``optimized_cost_eur <= baseline_cost_eur``
     holds unconditionally.

2. Industrial Drying / Kiln Moisture Kinetics & Thermal-Electric Flexibility:
   - Piecewise-analytical integration of batch dry-basis moisture content ``X(t)`` across
     constant-rate (``X > X_c``) and falling-rate (``X <= X_c``, Lewis ``n=1`` / Page ``n>0``
     thin-layer kinetics) regimes, plus exact inversion for required thermal energy.
   - Hybrid electric-IR/heat-pump + gas-burner fuel switching and exact merit-order optimal
     batch-energy scheduling under final moisture specification ``X(T) <= X_target``
     (with optional lower moisture floor) and maximum product temperature safety limit.

3. Co-Optimized Industrial Plant Portfolio:
   - Combines TMP refiner flexibility and drying kiln fuel-switching/load-shifting under an
     optional shared industrial feeder cap using exact Lagrangian dual bisection + convex PWL
     Backward Slope Trick DP + exact convex-combination primal recovery with a proven
     analytical duality-gap upper bound.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants & numerical thresholds
# ---------------------------------------------------------------------------
_DECOUPLED_ALPHA_THRESHOLD: float = 1e-300
_RENORM_SCALE_THRESHOLD: float = 1e-6
_CHUNK_MAX_SIZE: int = 128
_FEAS_ABS_TOL: float = 1e-11
_FEAS_REL_TOL: float = 1e-11
_SLOPE_TIE_TOL: float = 0.0

_DEFAULT_DT_H: float = 1.0
_DEFAULT_TMP_SPECIFIC_ENERGY_MWH_PER_ADT: float = 2.1
_DEFAULT_TMP_MIN_LOAD_MW: float = 0.0
_DEFAULT_TMP_MAX_LOAD_MW: float = 20.0
_DEFAULT_TMP_STANDBY_MW: float = 0.0
_DEFAULT_CHEST_MIN_ADT: float = 0.0
_DEFAULT_CHEST_MAX_ADT: float = 100.0
_DEFAULT_CHEST_INITIAL_ADT: float = 50.0
_DEFAULT_STEAM_RECOVERY_RATIO: float = 0.0
_DEFAULT_STEAM_VALUE_EUR_PER_MWH_TH: float = 0.0
_DEFAULT_GRID_EMISSION_TCO2_PER_MWH: float = 0.389
_DEFAULT_GAS_EMISSION_TCO2_PER_MWH: float = 0.202
_DEFAULT_STEAM_DISPLACED_TCO2_PER_MWH_TH: float = 0.202 / 0.88

_DEFAULT_KILN_DRY_MASS_TONNES: float = 10.0
_DEFAULT_KILN_INITIAL_MOISTURE: float = 0.60
_DEFAULT_KILN_CRITICAL_MOISTURE: float = 0.25
_DEFAULT_KILN_EQ_MOISTURE: float = 0.05
_DEFAULT_KILN_TARGET_MOISTURE: float = 0.10
_DEFAULT_KILN_PAGE_N: float = 1.0
_DEFAULT_KILN_LATENT_HEAT_MWH_PER_TONNE: float = 0.627
_DEFAULT_KILN_EVAP_EFFICIENCY: float = 1.0
_DEFAULT_KILN_ELECTRIC_MAX_TH_MW: float = 5.0
_DEFAULT_KILN_ELECTRIC_COP: float = 1.0
_DEFAULT_KILN_GAS_MAX_TH_MW: float = 5.0
_DEFAULT_KILN_GAS_EFFICIENCY: float = 0.88
_DEFAULT_KILN_AMBIENT_TEMP_C: float = 20.0
_DEFAULT_KILN_MAX_TEMP_C: float = 140.0
_DEFAULT_KILN_THERMAL_RESISTANCE_C_PER_MW: float = 20.0


# ---------------------------------------------------------------------------
# Input validation & sequence helpers
# ---------------------------------------------------------------------------
def _require_finite_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_series(
    name: str,
    value: Any,
    horizon: int,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> list[float]:
    """Expand a scalar or sequence into a fresh list[float] of length ``horizon``."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _require_finite_float(name, value)
        if strictly_positive and scalar <= 0.0:
            raise ValueError(f"{name} must be > 0, got {scalar}")
        if min_value is not None and scalar < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {scalar}")
        return [scalar] * horizon

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        if len(value) != horizon:
            raise ValueError(
                f"{name} length {len(value)} does not match horizon {horizon}"
            )
        result: list[float] = []
        for idx, item in enumerate(value):
            val = _require_finite_float(f"{name}[{idx}]", item)
            if strictly_positive and val <= 0.0:
                raise ValueError(f"{name}[{idx}] must be > 0, got {val}")
            if min_value is not None and val < min_value:
                raise ValueError(f"{name}[{idx}] must be >= {min_value}, got {val}")
            result.append(val)
        return result

    raise ValueError(f"{name} must be a finite number or sequence of length {horizon}")


def _extract_prices(
    params: dict[str, Any], key: str = "electricity_prices_eur_per_mwh"
) -> list[float]:
    raw = params.get(key)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise ValueError(f"{key} must be a non-empty sequence of finite floats")
    if len(raw) == 0:
        raise ValueError(f"{key} must be non-empty")
    return [_require_finite_float(f"{key}[{i}]", v) for i, v in enumerate(raw)]


def _clip(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _is_decoupled_alpha(alpha: float) -> bool:
    return alpha < _DECOUPLED_ALPHA_THRESHOLD


# ---------------------------------------------------------------------------
# Core Numerical Engine: Chunked Convex PWL + Backward Slope Trick DP
# ---------------------------------------------------------------------------
@dataclass
class _PWLChunk:
    slopes: list[float]
    widths: list[float]
    total_width: float


class _ChunkedConvexPWL:
    """Convex piecewise-linear function on ``[x_min, x_max]`` using 2-level sorted chunks.

    Each stored segment ``(raw_slope, raw_width)`` maps to actual coordinates via:
    - ``actual_slope = raw_slope * slope_scale``
    - ``actual_width = raw_width / slope_scale``

    When ``slope_scale`` drops below ``_RENORM_SCALE_THRESHOLD`` (including any tiny
    ``alpha < 1e-6``), retained segments are renormalized immediately to ``slope_scale = 1.0``.
    Right-tail clipping uses a left-walk whenever ``max_raw < 0.5 * total_raw_width`` so
    tiny ``alpha`` values never suffer ``total_raw_width - max_raw`` catastrophic cancellation.
    """

    def __init__(self, x_min: float, x_max: float) -> None:
        self.x_min: float = x_min
        self.x_max: float = x_max
        self.slope_scale: float = 1.0
        self._chunks: list[_PWLChunk] = []
        self._chunk_max_slopes: list[float] = []
        width = x_max - x_min
        if width > 0.0:
            self._chunks.append(_PWLChunk([0.0], [width], width))
            self._chunk_max_slopes.append(0.0)

    def total_raw_width(self) -> float:
        return math.fsum(c.total_width for c in self._chunks)

    def _clear(self) -> None:
        self._chunks.clear()
        self._chunk_max_slopes.clear()

    def _rebuild_chunk_max(self) -> None:
        self._chunk_max_slopes = [c.slopes[-1] for c in self._chunks]

    def shift_domain(self, delta_min: float, delta_max: float) -> None:
        self.x_min += delta_min
        self.x_max += delta_max

    def insert_segment(self, actual_slope: float, actual_width: float) -> None:
        if actual_width <= 0.0:
            return
        raw_slope = actual_slope / self.slope_scale
        raw_width = actual_width * self.slope_scale
        if raw_width <= 0.0:
            return

        if not self._chunks:
            self._chunks.append(_PWLChunk([raw_slope], [raw_width], raw_width))
            self._chunk_max_slopes.append(raw_slope)
            return

        c_idx = bisect.bisect_left(self._chunk_max_slopes, raw_slope)
        if c_idx == len(self._chunks):
            c_idx -= 1
        chunk = self._chunks[c_idx]
        pos = bisect.bisect_left(chunk.slopes, raw_slope)
        if pos < len(chunk.slopes) and chunk.slopes[pos] == raw_slope:
            chunk.widths[pos] += raw_width
            chunk.total_width = math.fsum(chunk.widths)
            return

        chunk.slopes.insert(pos, raw_slope)
        chunk.widths.insert(pos, raw_width)
        chunk.total_width = math.fsum(chunk.widths)
        self._chunk_max_slopes[c_idx] = chunk.slopes[-1]

        if len(chunk.slopes) > _CHUNK_MAX_SIZE:
            mid = len(chunk.slopes) // 2
            left_s = chunk.slopes[:mid]
            left_w = chunk.widths[:mid]
            right_s = chunk.slopes[mid:]
            right_w = chunk.widths[mid:]
            chunk.slopes = left_s
            chunk.widths = left_w
            chunk.total_width = math.fsum(left_w)
            right_chunk = _PWLChunk(right_s, right_w, math.fsum(right_w))
            self._chunks.insert(c_idx + 1, right_chunk)
            self._chunk_max_slopes[c_idx] = left_s[-1]
            self._chunk_max_slopes.insert(c_idx + 1, right_s[-1])

    def level_for_slope(
        self, target_actual_slope: float, *, include_equal: bool = False
    ) -> float:
        """Return ``z* in [x_min, x_max]`` where subdifferential crosses ``target_actual_slope``."""
        if not self._chunks or self.x_max <= self.x_min:
            return self.x_min
        raw_target = target_actual_slope / self.slope_scale
        width_parts: list[float] = []
        for c_idx, chunk in enumerate(self._chunks):
            c_max = self._chunk_max_slopes[c_idx]
            if (c_max <= raw_target) if include_equal else (c_max < raw_target):
                width_parts.append(chunk.total_width)
                continue
            pos = (
                bisect.bisect_right(chunk.slopes, raw_target)
                if include_equal
                else bisect.bisect_left(chunk.slopes, raw_target)
            )
            if pos > 0:
                width_parts.append(math.fsum(chunk.widths[:pos]))
            break
        raw_sum = math.fsum(width_parts)
        return _clip(self.x_min + raw_sum / self.slope_scale, self.x_min, self.x_max)

    def _trim_left_raw(self, drop_raw: float) -> None:
        if drop_raw <= 0.0 or not self._chunks:
            return
        rem = drop_raw
        first_keep = 0
        n_chunks = len(self._chunks)
        while first_keep < n_chunks and self._chunks[first_keep].total_width <= rem:
            rem -= self._chunks[first_keep].total_width
            first_keep += 1
        if first_keep > 0:
            del self._chunks[:first_keep]
            del self._chunk_max_slopes[:first_keep]
        if not self._chunks or rem <= 0.0:
            return

        chunk = self._chunks[0]
        idx = 0
        n_seg = len(chunk.widths)
        while idx < n_seg and chunk.widths[idx] <= rem:
            rem -= chunk.widths[idx]
            idx += 1
        if idx >= n_seg:
            del self._chunks[0]
            del self._chunk_max_slopes[0]
            return
        if idx > 0:
            del chunk.slopes[:idx]
            del chunk.widths[:idx]
        if rem > 0.0:
            chunk.widths[0] -= rem
        chunk.total_width = math.fsum(chunk.widths)
        self._chunk_max_slopes[0] = chunk.slopes[-1]

    def _keep_left_raw(self, max_raw: float) -> None:
        """Retain exactly ``max_raw`` width by walking from the LEFT (zero cancellation)."""
        if max_raw <= 0.0 or not self._chunks:
            self._clear()
            return
        rem = max_raw
        new_chunks: list[_PWLChunk] = []
        new_max_slopes: list[float] = []
        for chunk in self._chunks:
            if chunk.total_width <= rem:
                new_chunks.append(chunk)
                new_max_slopes.append(chunk.slopes[-1])
                rem -= chunk.total_width
                if rem <= 0.0:
                    break
                continue
            # Truncate inside this chunk from the left
            kept_s: list[float] = []
            kept_w: list[float] = []
            for s_val, w_val in zip(chunk.slopes, chunk.widths):
                if w_val <= rem:
                    kept_s.append(s_val)
                    kept_w.append(w_val)
                    rem -= w_val
                    if rem <= 0.0:
                        break
                else:
                    if rem > 0.0:
                        kept_s.append(s_val)
                        kept_w.append(rem)
                    rem = 0.0
                    break
            if kept_s:
                new_chunks.append(_PWLChunk(kept_s, kept_w, math.fsum(kept_w)))
                new_max_slopes.append(kept_s[-1])
            break
        self._chunks = new_chunks
        self._chunk_max_slopes = new_max_slopes

    def _trim_right_raw(self, drop_raw: float) -> None:
        if drop_raw <= 0.0 or not self._chunks:
            return
        rem = drop_raw
        while self._chunks and self._chunks[-1].total_width <= rem:
            rem -= self._chunks[-1].total_width
            self._chunks.pop()
            self._chunk_max_slopes.pop()
        if not self._chunks or rem <= 0.0:
            return

        chunk = self._chunks[-1]
        while chunk.widths and chunk.widths[-1] <= rem:
            rem -= chunk.widths[-1]
            chunk.slopes.pop()
            chunk.widths.pop()
        if not chunk.widths:
            self._chunks.pop()
            self._chunk_max_slopes.pop()
            return
        if rem > 0.0:
            chunk.widths[-1] -= rem
        chunk.total_width = math.fsum(chunk.widths)
        self._chunk_max_slopes[-1] = chunk.slopes[-1]

    def clip_domain_and_scale(
        self, alpha: float, env_min: float, env_max: float
    ) -> None:
        """Restrict ``W(y)`` to ``y in [alpha * env_min, alpha * env_max]`` and map ``s = y / alpha``."""
        y_env_lo = alpha * env_min
        y_env_hi = alpha * env_max
        scale_ref = max(
            1.0,
            abs(self.x_min),
            abs(self.x_max),
            abs(y_env_lo),
            abs(y_env_hi),
        )
        tol = _FEAS_REL_TOL * scale_ref
        if self.x_min > y_env_hi + tol or self.x_max < y_env_lo - tol:
            raise ValueError(
                f"Infeasible storage domain during backward DP: "
                f"W=[{self.x_min:.6g}, {self.x_max:.6g}], "
                f"alpha*env=[{y_env_lo:.6g}, {y_env_hi:.6g}]"
            )

        if self.x_min <= y_env_lo:
            y_lo = y_env_lo
            s_lo = env_min
            from_env_lo = True
        else:
            y_lo = min(self.x_min, y_env_hi)
            s_lo = _clip(y_lo / alpha, env_min, env_max)
            from_env_lo = False

        if self.x_max >= y_env_hi:
            y_hi = y_env_hi
            s_hi = env_max
            from_env_hi = True
        else:
            y_hi = max(self.x_max, y_env_lo)
            s_hi = _clip(y_hi / alpha, env_min, env_max)
            from_env_hi = False

        if s_lo > s_hi:
            mid = _clip(0.5 * (s_lo + s_hi), env_min, env_max)
            s_lo = mid
            s_hi = mid

        drop_left_y = max(0.0, y_lo - self.x_min)
        if from_env_lo and from_env_hi:
            keep_y = alpha * max(0.0, s_hi - s_lo)
        else:
            keep_y = max(0.0, y_hi - y_lo)

        drop_left_raw = drop_left_y * self.slope_scale
        max_raw = keep_y * self.slope_scale

        self._trim_left_raw(drop_left_raw)
        total_raw = self.total_raw_width()
        if max_raw <= 0.0 or total_raw <= 0.0:
            self._clear()
        elif max_raw < total_raw:
            if max_raw < 0.5 * total_raw:
                self._keep_left_raw(max_raw)
            else:
                self._trim_right_raw(total_raw - max_raw)

        self.x_min = s_lo
        self.x_max = s_hi

        new_scale = self.slope_scale * alpha
        if new_scale < _RENORM_SCALE_THRESHOLD:
            if self._chunks:
                for chunk in self._chunks:
                    chunk.slopes = [m * new_scale for m in chunk.slopes]
                    chunk.widths = [w / new_scale for w in chunk.widths]
                    chunk.total_width = math.fsum(chunk.widths)
                self._rebuild_chunk_max()
            self.slope_scale = 1.0
        else:
            self.slope_scale = new_scale


def _compute_reachability_envelope(
    *,
    s_init: float,
    s_min: float,
    s_max: float,
    s_term_min: float,
    s_term_max: float,
    alpha: float,
    q_min: Sequence[float],
    q_max: Sequence[float],
    draw: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Compute exact forward-backward intersected viable reachability envelope ``[env_min, env_max]``.

    Handles ``alpha == 0.0`` and subnormal ``alpha < 1e-300`` as decoupled across both passes.
    """
    horizon = len(q_min)
    decoupled = _is_decoupled_alpha(alpha)

    fwd_min: list[float] = [0.0] * (horizon + 1)
    fwd_max: list[float] = [0.0] * (horizon + 1)
    fwd_min[0] = s_init
    fwd_max[0] = s_init

    for t in range(horizon):
        if q_min[t] > q_max[t] + _FEAS_ABS_TOL:
            raise ValueError(
                f"Infeasible production bounds at step {t}: q_min={q_min[t]} > q_max={q_max[t]}"
            )
        if decoupled:
            lo = q_min[t] - draw[t]
            hi = q_max[t] - draw[t]
        else:
            lo = alpha * fwd_min[t] + q_min[t] - draw[t]
            hi = alpha * fwd_max[t] + q_max[t] - draw[t]

        b_lo = s_term_min if t + 1 == horizon else s_min
        b_hi = s_term_max if t + 1 == horizon else s_max

        nxt_lo = max(b_lo, lo)
        nxt_hi = min(b_hi, hi)
        tol = _FEAS_REL_TOL * max(1.0, abs(b_lo), abs(b_hi), abs(lo), abs(hi))
        if nxt_lo > nxt_hi:
            if nxt_lo - nxt_hi <= tol:
                mid = _clip(0.5 * (nxt_lo + nxt_hi), b_lo, b_hi)
                nxt_lo = mid
                nxt_hi = mid
            else:
                raise ValueError(
                    f"Infeasible pulp-chest trajectory at step {t + 1}: "
                    f"reachable=[{lo:.6g}, {hi:.6g}], allowed=[{b_lo:.6g}, {b_hi:.6g}]"
                )
        fwd_min[t + 1] = nxt_lo
        fwd_max[t + 1] = nxt_hi

    env_min = list(fwd_min)
    env_max = list(fwd_max)
    if decoupled:
        return env_min, env_max

    for t in range(horizon - 1, -1, -1):
        y_req_lo = env_min[t + 1] - q_max[t] + draw[t]
        y_req_hi = env_max[t + 1] - q_min[t] + draw[t]
        y_fwd_lo = alpha * fwd_min[t]
        y_fwd_hi = alpha * fwd_max[t]
        tol = _FEAS_REL_TOL * max(
            1.0, abs(y_req_lo), abs(y_req_hi), abs(y_fwd_lo), abs(y_fwd_hi)
        )
        if y_req_lo > y_fwd_hi + tol or y_req_hi < y_fwd_lo - tol:
            raise ValueError(
                f"Infeasible terminal constraint propagation at step {t}: "
                f"required_alpha_s=[{y_req_lo:.6g}, {y_req_hi:.6g}], "
                f"forward_alpha_s=[{y_fwd_lo:.6g}, {y_fwd_hi:.6g}]"
            )
        if y_req_lo <= y_fwd_lo:
            s_lo = fwd_min[t]
        else:
            s_lo = _clip(y_req_lo / alpha, fwd_min[t], fwd_max[t])
        if y_req_hi >= y_fwd_hi:
            s_hi = fwd_max[t]
        else:
            s_hi = _clip(y_req_hi / alpha, fwd_min[t], fwd_max[t])
        if s_lo > s_hi:
            mid = _clip(0.5 * (s_lo + s_hi), fwd_min[t], fwd_max[t])
            s_lo = mid
            s_hi = mid
        env_min[t] = s_lo
        env_max[t] = s_hi

    return env_min, env_max


def _minimize_pwl_on_interval(
    segments: Sequence[tuple[float, float]],
    q_min: float,
    q_lo: float,
    q_hi: float,
    *,
    prefer_high_q: bool = False,
) -> float:
    """Minimize a convex PWL function with sorted ``(slope, width)`` segments on ``[q_lo, q_hi]``."""
    delta_lo = max(0.0, q_lo - q_min)
    delta_hi = max(delta_lo, q_hi - q_min)
    delta = 0.0
    for slope, width in segments:
        if (slope <= 0.0) if prefer_high_q else (slope < 0.0):
            delta += width
        else:
            break
    return q_min + _clip(delta, delta_lo, delta_hi)


def _solve_storage_dp(
    *,
    s_init: float,
    env_min: Sequence[float],
    env_max: Sequence[float],
    alpha: float,
    q_min: Sequence[float],
    q_max: Sequence[float],
    draw: Sequence[float],
    step_segments: Sequence[Sequence[tuple[float, float]]],
    include_equal_slope: bool = False,
) -> tuple[list[float], list[float]]:
    """Solve convex PWL storage optimization via Backward Slope Trick DP + Contractive Forward Rollout.

    ``step_segments[t]`` is a non-decreasing sequence of ``(slope_eur_per_adt, width_adt)``
    segments covering ``[q_min[t], q_max[t]]``.
    """
    horizon = len(q_min)
    decoupled = _is_decoupled_alpha(alpha)

    if decoupled:
        q_opt: list[float] = [0.0] * horizon
        s_opt: list[float] = [0.0] * (horizon + 1)
        s_opt[0] = s_init
        for t in range(horizon):
            q_lo = max(q_min[t], env_min[t + 1] + draw[t])
            q_hi = min(q_max[t], env_max[t + 1] + draw[t])
            if q_lo > q_hi:
                mid = _clip(0.5 * (q_lo + q_hi), q_min[t], q_max[t])
                q_lo = mid
                q_hi = mid
            qt = _minimize_pwl_on_interval(
                step_segments[t],
                q_min[t],
                q_lo,
                q_hi,
                prefer_high_q=include_equal_slope,
            )
            q_opt[t] = _clip(qt, q_min[t], q_max[t])
            s_opt[t + 1] = _clip(q_opt[t] - draw[t], env_min[t + 1], env_max[t + 1])
        return q_opt, s_opt

    # Backward Slope Trick DP
    pwl = _ChunkedConvexPWL(env_min[horizon], env_max[horizon])
    thresholds: list[list[float]] = [[] for _ in range(horizon)]
    v_dom_min: list[float] = [0.0] * (horizon + 1)
    v_dom_max: list[float] = [0.0] * (horizon + 1)
    v_dom_min[horizon] = env_min[horizon]
    v_dom_max[horizon] = env_max[horizon]

    for t in range(horizon - 1, -1, -1):
        segs = step_segments[t]
        thresholds[t] = [
            pwl.level_for_slope(-slope, include_equal=include_equal_slope)
            for slope, _width in segs
        ]

        # Infimal convolution W_t(y) = min_{Q} { f_t(Q) + V_{t+1}(y + Q - D_t) }
        pwl.shift_domain(-q_max[t] + draw[t], -q_min[t] + draw[t])
        for slope, width in segs:
            if width > 0.0:
                pwl.insert_segment(-slope, width)

        pwl.clip_domain_and_scale(alpha, env_min[t], env_max[t])
        v_dom_min[t] = pwl.x_min
        v_dom_max[t] = pwl.x_max

    # Contractive Forward Primal Rollout
    q_opt = [0.0] * horizon
    s_opt = [0.0] * (horizon + 1)
    s_opt[0] = s_init

    for t in range(horizon):
        y_base = alpha * s_opt[t] - draw[t]
        z_lo = max(v_dom_min[t + 1], y_base + q_min[t])
        z_hi = min(v_dom_max[t + 1], y_base + q_max[t])
        if z_lo > z_hi:
            mid = _clip(0.5 * (z_lo + z_hi), v_dom_min[t + 1], v_dom_max[t + 1])
            z_lo = mid
            z_hi = mid

        # Evaluate unconstrained convex optimal delta_q across PWL segments of f_t(Q)
        q_cur = 0.0
        segs = step_segments[t]
        z_targets = thresholds[t]
        z_start = y_base + q_min[t]
        for (_slope, width), z_star in zip(segs, z_targets):
            if width <= 0.0:
                continue
            q_star = z_star - z_start
            if q_cur < q_star:
                advance = min(width, q_star - q_cur)
                q_cur += advance
            else:
                break

        z_desired = _clip(z_start + q_cur, z_lo, z_hi)
        qt = _clip(z_desired - y_base, q_min[t], q_max[t])
        q_opt[t] = qt
        s_opt[t + 1] = _clip(y_base + qt, v_dom_min[t + 1], v_dom_max[t + 1])

    return q_opt, s_opt


def _rollout_tmp_baseline(
    *,
    s_init: float,
    env_min: Sequence[float],
    env_max: Sequence[float],
    alpha: float,
    q_min: Sequence[float],
    q_max: Sequence[float],
    draw: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Constant-tracking (pulp-draw-matching) TMP baseline within the exact viable envelope."""
    horizon = len(q_min)
    decoupled = _is_decoupled_alpha(alpha)
    q_base: list[float] = [0.0] * horizon
    s_base: list[float] = [0.0] * (horizon + 1)
    s_base[0] = s_init

    for t in range(horizon):
        y_base = -draw[t] if decoupled else (alpha * s_base[t] - draw[t])
        z_lo = max(env_min[t + 1], y_base + q_min[t])
        z_hi = min(env_max[t + 1], y_base + q_max[t])
        if z_lo > z_hi:
            mid = _clip(0.5 * (z_lo + z_hi), env_min[t + 1], env_max[t + 1])
            z_lo = mid
            z_hi = mid
        # Pulp-draw-matching target Q = draw[t] (constant chest level when alpha == 1)
        z_target = _clip(y_base + draw[t], z_lo, z_hi)
        qt = _clip(z_target - y_base, q_min[t], q_max[t])
        q_base[t] = qt
        s_base[t + 1] = _clip(y_base + qt, env_min[t + 1], env_max[t + 1])

    return q_base, s_base


# ---------------------------------------------------------------------------
# Component 1: Paper-Mill TMP Refiner & Pulp-Chest Buffer Flexibility
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _TMPInputs:
    horizon: int
    dt_h: float
    elec_prices: list[float]
    draw_adt: list[float]
    specific_energy: float
    min_load_mw: list[float]
    max_load_mw: list[float]
    standby_mw: float
    q_min_adt: list[float]
    q_max_adt: list[float]
    chest_min: float
    chest_max: float
    chest_init: float
    chest_term_min: float
    chest_term_max: float
    alpha: float
    steam_ratio: float
    steam_value: list[float]
    grid_ef: list[float]
    steam_displaced_ef: float
    marginal_q_cost: list[float]


def _parse_tmp_inputs(params: dict[str, Any]) -> _TMPInputs:
    elec_prices = _extract_prices(params, "electricity_prices_eur_per_mwh")
    horizon = len(elec_prices)
    dt_h = _require_finite_float("dt_h", params.get("dt_h", _DEFAULT_DT_H))
    if dt_h <= 0.0:
        raise ValueError(f"dt_h must be > 0, got {dt_h}")

    specific_energy = _require_finite_float(
        "specific_energy_mwh_per_adt",
        params.get(
            "specific_energy_mwh_per_adt", _DEFAULT_TMP_SPECIFIC_ENERGY_MWH_PER_ADT
        ),
    )
    if specific_energy <= 0.0:
        raise ValueError(
            f"specific_energy_mwh_per_adt must be > 0, got {specific_energy}"
        )

    draw_rate = _as_series(
        "pulp_draw_adt_per_h",
        params.get("pulp_draw_adt_per_h", 0.0),
        horizon,
        min_value=0.0,
    )
    draw_adt = [r * dt_h for r in draw_rate]

    min_load_mw = _as_series(
        "min_refiner_load_mw",
        params.get("min_refiner_load_mw", _DEFAULT_TMP_MIN_LOAD_MW),
        horizon,
        min_value=0.0,
    )
    max_load_mw = _as_series(
        "max_refiner_load_mw",
        params.get("max_refiner_load_mw", _DEFAULT_TMP_MAX_LOAD_MW),
        horizon,
        min_value=0.0,
    )
    standby_mw = _require_finite_float(
        "standby_power_mw", params.get("standby_power_mw", _DEFAULT_TMP_STANDBY_MW)
    )
    if standby_mw < 0.0:
        raise ValueError(f"standby_power_mw must be >= 0, got {standby_mw}")

    q_min_adt: list[float] = []
    q_max_adt: list[float] = []
    for t in range(horizon):
        if min_load_mw[t] > max_load_mw[t]:
            raise ValueError(
                f"min_refiner_load_mw[{t}] ({min_load_mw[t]}) > "
                f"max_refiner_load_mw[{t}] ({max_load_mw[t]})"
            )
        if standby_mw > min_load_mw[t]:
            raise ValueError(
                f"standby_power_mw ({standby_mw}) cannot exceed "
                f"min_refiner_load_mw[{t}] ({min_load_mw[t]})"
            )
        q_min_adt.append(((min_load_mw[t] - standby_mw) * dt_h) / specific_energy)
        q_max_adt.append(((max_load_mw[t] - standby_mw) * dt_h) / specific_energy)

    chest_min = _require_finite_float(
        "chest_min_adt", params.get("chest_min_adt", _DEFAULT_CHEST_MIN_ADT)
    )
    chest_max = _require_finite_float(
        "chest_max_adt", params.get("chest_max_adt", _DEFAULT_CHEST_MAX_ADT)
    )
    if chest_min < 0.0 or chest_max < chest_min:
        raise ValueError(
            f"Invalid chest bounds: chest_min_adt={chest_min}, chest_max_adt={chest_max}"
        )
    chest_init = _require_finite_float(
        "chest_initial_adt",
        params.get("chest_initial_adt", _DEFAULT_CHEST_INITIAL_ADT),
    )
    if chest_init < chest_min or chest_init > chest_max:
        raise ValueError(
            f"chest_initial_adt ({chest_init}) must lie within "
            f"[{chest_min}, {chest_max}]"
        )

    raw_target = params.get("chest_terminal_target_adt")
    if raw_target is not None:
        target = _require_finite_float("chest_terminal_target_adt", raw_target)
        term_min = target
        term_max = target
    else:
        raw_tmin = params.get("chest_terminal_min_adt")
        raw_tmax = params.get("chest_terminal_max_adt")
        term_min = (
            chest_min
            if raw_tmin is None
            else _require_finite_float("chest_terminal_min_adt", raw_tmin)
        )
        term_max = (
            chest_max
            if raw_tmax is None
            else _require_finite_float("chest_terminal_max_adt", raw_tmax)
        )
    term_min = max(chest_min, term_min)
    term_max = min(chest_max, term_max)
    if term_min > term_max:
        raise ValueError(
            f"Empty terminal chest range after clamping to chest bounds: "
            f"[{term_min}, {term_max}]"
        )

    raw_alpha = params.get("retention_alpha")
    if raw_alpha is not None:
        alpha = _require_finite_float("retention_alpha", raw_alpha)
        if alpha < 0.0 or alpha > 1.0:
            raise ValueError(f"retention_alpha must be in [0, 1], got {alpha}")
    else:
        decay_rate = _require_finite_float(
            "decay_rate_per_h", params.get("decay_rate_per_h", 0.0)
        )
        if decay_rate < 0.0:
            raise ValueError(f"decay_rate_per_h must be >= 0, got {decay_rate}")
        alpha = math.exp(-decay_rate * dt_h)

    steam_ratio = _require_finite_float(
        "steam_recovery_mwh_th_per_mwh_e",
        params.get("steam_recovery_mwh_th_per_mwh_e", _DEFAULT_STEAM_RECOVERY_RATIO),
    )
    if steam_ratio < 0.0 or steam_ratio > 1.0:
        raise ValueError(
            f"steam_recovery_mwh_th_per_mwh_e must be in [0, 1], got {steam_ratio}"
        )
    steam_value = _as_series(
        "steam_value_eur_per_mwh_th",
        params.get("steam_value_eur_per_mwh_th", _DEFAULT_STEAM_VALUE_EUR_PER_MWH_TH),
        horizon,
    )
    grid_ef = _as_series(
        "grid_emission_factor_tco2_per_mwh",
        params.get(
            "grid_emission_factor_tco2_per_mwh", _DEFAULT_GRID_EMISSION_TCO2_PER_MWH
        ),
        horizon,
        min_value=0.0,
    )
    steam_displaced_ef = _require_finite_float(
        "steam_displaced_emission_factor_tco2_per_mwh_th",
        params.get(
            "steam_displaced_emission_factor_tco2_per_mwh_th",
            _DEFAULT_STEAM_DISPLACED_TCO2_PER_MWH_TH,
        ),
    )
    if steam_displaced_ef < 0.0:
        raise ValueError(
            f"steam_displaced_emission_factor_tco2_per_mwh_th must be >= 0, got {steam_displaced_ef}"
        )

    marginal_q_cost = [
        specific_energy * (elec_prices[t] - steam_ratio * steam_value[t])
        for t in range(horizon)
    ]

    return _TMPInputs(
        horizon=horizon,
        dt_h=dt_h,
        elec_prices=elec_prices,
        draw_adt=draw_adt,
        specific_energy=specific_energy,
        min_load_mw=min_load_mw,
        max_load_mw=max_load_mw,
        standby_mw=standby_mw,
        q_min_adt=q_min_adt,
        q_max_adt=q_max_adt,
        chest_min=chest_min,
        chest_max=chest_max,
        chest_init=chest_init,
        chest_term_min=term_min,
        chest_term_max=term_max,
        alpha=alpha,
        steam_ratio=steam_ratio,
        steam_value=steam_value,
        grid_ef=grid_ef,
        steam_displaced_ef=steam_displaced_ef,
        marginal_q_cost=marginal_q_cost,
    )


def _summarize_tmp_dispatch(
    inp: _TMPInputs,
    q_adt: Sequence[float],
    s_adt: Sequence[float],
) -> dict[str, Any]:
    horizon = inp.horizon
    dt_h = inp.dt_h
    inv_dt = 1.0 / dt_h
    power_mw: list[float] = []
    elec_mwh: list[float] = []
    prod_elec_mwh: list[float] = []
    steam_mwh_th: list[float] = []
    elec_costs: list[float] = []
    steam_credits: list[float] = []
    co2_gross_list: list[float] = []
    co2_offset_list: list[float] = []

    for t in range(horizon):
        e_prod = inp.specific_energy * q_adt[t]
        e_stby = inp.standby_mw * dt_h
        e_tot = e_stby + e_prod
        p_tot = e_tot * inv_dt
        steam = inp.steam_ratio * e_prod
        power_mw.append(p_tot)
        elec_mwh.append(e_tot)
        prod_elec_mwh.append(e_prod)
        steam_mwh_th.append(steam)
        elec_costs.append(inp.elec_prices[t] * e_tot)
        steam_credits.append(inp.steam_value[t] * steam)
        co2_gross_list.append(inp.grid_ef[t] * e_tot)
        co2_offset_list.append(inp.steam_displaced_ef * steam)

    elec_cost_eur = math.fsum(elec_costs)
    steam_val_eur = math.fsum(steam_credits)
    net_cost_eur = elec_cost_eur - steam_val_eur
    co2_gross = math.fsum(co2_gross_list)
    co2_offset = math.fsum(co2_offset_list)

    return {
        "refiner_power_mw": power_mw,
        "pulp_production_adt": list(q_adt),
        "chest_level_adt": list(s_adt),
        "electricity_mwh": elec_mwh,
        "productive_electricity_mwh": prod_elec_mwh,
        "standby_electricity_mwh": [inp.standby_mw * dt_h] * horizon,
        "steam_recovered_mwh_th": steam_mwh_th,
        "total_electricity_mwh": math.fsum(elec_mwh),
        "total_pulp_produced_adt": math.fsum(q_adt),
        "total_pulp_drawn_adt": math.fsum(inp.draw_adt),
        "total_steam_recovered_mwh_th": math.fsum(steam_mwh_th),
        "electricity_cost_eur": elec_cost_eur,
        "steam_recovery_value_eur": steam_val_eur,
        "net_cost_eur": net_cost_eur,
        "peak_power_mw": max(power_mw) if power_mw else 0.0,
        "co2_gross_tco2": co2_gross,
        "co2_steam_offset_tco2": co2_offset,
        "co2_net_tco2": co2_gross - co2_offset,
    }


def optimize_tmp_pulp_chest(params: dict[str, Any]) -> dict[str, Any]:
    """Optimize Paper-Mill TMP refiner dispatch with pulp-chest inventory buffering.

    Uses Backward Slope Trick DP + Contractive Forward Primal Rollout over the exact
    forward-backward intersected reachability envelope, and compares against a
    constant-tracking (pulp-draw-matching) baseline under identical constraints.
    """
    inp = _parse_tmp_inputs(params)
    env_min, env_max = _compute_reachability_envelope(
        s_init=inp.chest_init,
        s_min=inp.chest_min,
        s_max=inp.chest_max,
        s_term_min=inp.chest_term_min,
        s_term_max=inp.chest_term_max,
        alpha=inp.alpha,
        q_min=inp.q_min_adt,
        q_max=inp.q_max_adt,
        draw=inp.draw_adt,
    )

    step_segments = [
        [(inp.marginal_q_cost[t], max(0.0, inp.q_max_adt[t] - inp.q_min_adt[t]))]
        for t in range(inp.horizon)
    ]

    q_opt, s_opt = _solve_storage_dp(
        s_init=inp.chest_init,
        env_min=env_min,
        env_max=env_max,
        alpha=inp.alpha,
        q_min=inp.q_min_adt,
        q_max=inp.q_max_adt,
        draw=inp.draw_adt,
        step_segments=step_segments,
    )
    q_base, s_base = _rollout_tmp_baseline(
        s_init=inp.chest_init,
        env_min=env_min,
        env_max=env_max,
        alpha=inp.alpha,
        q_min=inp.q_min_adt,
        q_max=inp.q_max_adt,
        draw=inp.draw_adt,
    )

    opt_summary = _summarize_tmp_dispatch(inp, q_opt, s_opt)
    base_summary = _summarize_tmp_dispatch(inp, q_base, s_base)

    # Guard against 1-ULP rounding noise when baseline is already optimal
    if opt_summary["net_cost_eur"] > base_summary["net_cost_eur"]:
        diff = opt_summary["net_cost_eur"] - base_summary["net_cost_eur"]
        scale = max(1.0, abs(base_summary["net_cost_eur"]))
        if diff <= 1e-9 * scale:
            opt_summary = base_summary

    opt_cost = opt_summary["net_cost_eur"]
    base_cost = base_summary["net_cost_eur"]
    savings_eur = base_cost - opt_cost
    savings_pct = (
        (savings_eur / abs(base_cost)) * 100.0 if abs(base_cost) > 1e-12 else 0.0
    )
    term_level = opt_summary["chest_level_adt"][-1]
    term_tol = 1e-9 * max(1.0, abs(inp.chest_max))
    term_ok = (
        (inp.chest_term_min - term_tol) <= term_level <= (inp.chest_term_max + term_tol)
    )

    return {
        "status": "optimal",
        "horizon_steps": inp.horizon,
        "dt_h": inp.dt_h,
        "retention_alpha": inp.alpha,
        "is_decoupled_alpha": _is_decoupled_alpha(inp.alpha),
        "optimized": opt_summary,
        "baseline": base_summary,
        "kpis": {
            "optimized_cost_eur": opt_cost,
            "baseline_cost_eur": base_cost,
            "cost_savings_eur": savings_eur,
            "cost_savings_pct": savings_pct,
            "peak_demand_reduction_kw": (
                base_summary["peak_power_mw"] - opt_summary["peak_power_mw"]
            )
            * 1000.0,
            "co2_abatement_tco2": (
                base_summary["co2_net_tco2"] - opt_summary["co2_net_tco2"]
            ),
            "steam_recovery_value_eur": opt_summary["steam_recovery_value_eur"],
            "steam_recovery_value_delta_eur": (
                opt_summary["steam_recovery_value_eur"]
                - base_summary["steam_recovery_value_eur"]
            ),
            "production_quota_met": True,
            "terminal_constraint_met": term_ok,
        },
        "reachability": {
            "env_min_adt": env_min,
            "env_max_adt": env_max,
        },
    }


# ---------------------------------------------------------------------------
# Component 2: Industrial Drying / Kiln Moisture Kinetics & Thermal-Electric Flex
# ---------------------------------------------------------------------------
def _validate_moisture_params(
    *,
    dry_mass_tonnes: float,
    initial_moisture: float,
    critical_moisture: float,
    equilibrium_moisture: float,
    page_exponent_n: float,
    latent_heat_mwh_per_tonne: float,
    evaporation_efficiency: float,
) -> None:
    if dry_mass_tonnes <= 0.0:
        raise ValueError(f"dry_mass_tonnes must be > 0, got {dry_mass_tonnes}")
    if equilibrium_moisture < 0.0:
        raise ValueError(
            f"equilibrium_moisture must be >= 0, got {equilibrium_moisture}"
        )
    if critical_moisture <= equilibrium_moisture:
        raise ValueError(
            f"critical_moisture ({critical_moisture}) must be > "
            f"equilibrium_moisture ({equilibrium_moisture})"
        )
    if initial_moisture <= equilibrium_moisture:
        raise ValueError(
            f"initial_moisture ({initial_moisture}) must be > "
            f"equilibrium_moisture ({equilibrium_moisture})"
        )
    if page_exponent_n <= 0.0:
        raise ValueError(f"page_exponent_n must be > 0, got {page_exponent_n}")
    if latent_heat_mwh_per_tonne <= 0.0:
        raise ValueError(
            f"latent_heat_mwh_per_tonne must be > 0, got {latent_heat_mwh_per_tonne}"
        )
    if evaporation_efficiency <= 0.0 or evaporation_efficiency > 1.0:
        raise ValueError(
            f"evaporation_efficiency must be in (0, 1], got {evaporation_efficiency}"
        )


def _add_to_partials(partials: list[float], x: float) -> None:
    """Add ``x`` to non-overlapping Shewchuk partials in place (msum recipe)."""
    i = 0
    for y in partials:
        if abs(x) < abs(y):
            x, y = y, x
        hi = x + y
        lo = y - (hi - x)
        if lo:
            partials[i] = lo
            i += 1
        x = hi
    partials[i:] = [x]


def _moisture_at_effort(
    *,
    theta: float,
    initial_moisture: float,
    critical_moisture: float,
    equilibrium_moisture: float,
    page_exponent_n: float,
) -> float:
    """Exact piecewise-analytical dry-basis moisture ``X(theta)`` for constant + falling rate."""
    theta_c = max(0.0, initial_moisture - critical_moisture)
    if theta <= theta_c:
        return initial_moisture - theta
    x_fall_start = min(initial_moisture, critical_moisture)
    span = critical_moisture - equilibrium_moisture
    delta_theta = theta - theta_c
    ratio = delta_theta / span
    if ratio <= 0.0:
        return x_fall_start
    # Guard against overflow in ratio**n for very large drying effort
    if page_exponent_n > 1.0 and ratio > 1.0:
        log_arg = page_exponent_n * math.log(ratio)
        if log_arg > 700.0:
            return equilibrium_moisture
        arg = math.exp(log_arg)
    else:
        arg = ratio**page_exponent_n
    if arg > 745.0:
        return equilibrium_moisture
    return equilibrium_moisture + (x_fall_start - equilibrium_moisture) * math.exp(-arg)


def required_kiln_thermal_energy_mwh(
    *,
    dry_mass_tonnes: float,
    initial_moisture: float,
    critical_moisture: float,
    equilibrium_moisture: float,
    target_final_moisture: float,
    page_exponent_n: float = _DEFAULT_KILN_PAGE_N,
    latent_heat_mwh_per_tonne: float = _DEFAULT_KILN_LATENT_HEAT_MWH_PER_TONNE,
    evaporation_efficiency: float = _DEFAULT_KILN_EVAP_EFFICIENCY,
) -> float:
    """Exact thermal energy (MWh_th) required to dry batch from ``X_0`` to ``X_target``."""
    dry_mass = _require_finite_float("dry_mass_tonnes", dry_mass_tonnes)
    x0 = _require_finite_float("initial_moisture", initial_moisture)
    xc = _require_finite_float("critical_moisture", critical_moisture)
    xeq = _require_finite_float("equilibrium_moisture", equilibrium_moisture)
    x_tgt = _require_finite_float("target_final_moisture", target_final_moisture)
    n_exp = _require_finite_float("page_exponent_n", page_exponent_n)
    h_fg = _require_finite_float("latent_heat_mwh_per_tonne", latent_heat_mwh_per_tonne)
    eta = _require_finite_float("evaporation_efficiency", evaporation_efficiency)

    _validate_moisture_params(
        dry_mass_tonnes=dry_mass,
        initial_moisture=x0,
        critical_moisture=xc,
        equilibrium_moisture=xeq,
        page_exponent_n=n_exp,
        latent_heat_mwh_per_tonne=h_fg,
        evaporation_efficiency=eta,
    )
    if x_tgt <= xeq:
        raise ValueError(
            f"target_final_moisture ({x_tgt}) must be strictly > "
            f"equilibrium_moisture ({xeq})"
        )
    if x_tgt >= x0:
        return 0.0

    if x_tgt >= xc:
        theta_req = x0 - x_tgt
    else:
        theta_c = max(0.0, x0 - xc)
        x_fall_start = min(x0, xc)
        mr = (x_tgt - xeq) / (x_fall_start - xeq)
        neg_ln_mr = -math.log(mr)
        theta_fall = (xc - xeq) * (neg_ln_mr ** (1.0 / n_exp))
        theta_req = theta_c + theta_fall

    return (dry_mass * h_fg / eta) * theta_req


def simulate_kiln_moisture_kinetics(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate exact piecewise-analytical kiln drying moisture kinetics ``X(t)``."""
    raw_q = params.get("thermal_power_mw")
    if not isinstance(raw_q, Sequence) or isinstance(raw_q, (str, bytes, bytearray)):
        raise ValueError(
            "thermal_power_mw must be a non-empty sequence of finite floats"
        )
    if len(raw_q) == 0:
        raise ValueError("thermal_power_mw must be non-empty")
    horizon = len(raw_q)
    q_th = _as_series("thermal_power_mw", raw_q, horizon, min_value=0.0)

    dt_h = _require_finite_float("dt_h", params.get("dt_h", _DEFAULT_DT_H))
    if dt_h <= 0.0:
        raise ValueError(f"dt_h must be > 0, got {dt_h}")

    dry_mass = _require_finite_float(
        "dry_mass_tonnes",
        params.get("dry_mass_tonnes", _DEFAULT_KILN_DRY_MASS_TONNES),
    )
    x0 = _require_finite_float(
        "initial_moisture",
        params.get("initial_moisture", _DEFAULT_KILN_INITIAL_MOISTURE),
    )
    xc = _require_finite_float(
        "critical_moisture",
        params.get("critical_moisture", _DEFAULT_KILN_CRITICAL_MOISTURE),
    )
    xeq = _require_finite_float(
        "equilibrium_moisture",
        params.get("equilibrium_moisture", _DEFAULT_KILN_EQ_MOISTURE),
    )
    n_exp = _require_finite_float(
        "page_exponent_n", params.get("page_exponent_n", _DEFAULT_KILN_PAGE_N)
    )
    h_fg = _require_finite_float(
        "latent_heat_mwh_per_tonne",
        params.get(
            "latent_heat_mwh_per_tonne", _DEFAULT_KILN_LATENT_HEAT_MWH_PER_TONNE
        ),
    )
    eta = _require_finite_float(
        "evaporation_efficiency",
        params.get("evaporation_efficiency", _DEFAULT_KILN_EVAP_EFFICIENCY),
    )
    _validate_moisture_params(
        dry_mass_tonnes=dry_mass,
        initial_moisture=x0,
        critical_moisture=xc,
        equilibrium_moisture=xeq,
        page_exponent_n=n_exp,
        latent_heat_mwh_per_tonne=h_fg,
        evaporation_efficiency=eta,
    )

    amb_temp = _as_series(
        "ambient_temp_c",
        params.get("ambient_temp_c", _DEFAULT_KILN_AMBIENT_TEMP_C),
        horizon,
    )
    r_th = _require_finite_float(
        "thermal_resistance_c_per_mw",
        params.get(
            "thermal_resistance_c_per_mw", _DEFAULT_KILN_THERMAL_RESISTANCE_C_PER_MW
        ),
    )
    if r_th <= 0.0:
        raise ValueError(f"thermal_resistance_c_per_mw must be > 0, got {r_th}")

    effort_per_mwh = eta / (dry_mass * h_fg)
    theta_c = max(0.0, x0 - xc)
    moisture: list[float] = [x0]
    cum_theta: list[float] = [0.0]
    regimes: list[str] = []
    prod_temps: list[float] = []
    # Shewchuk partials of the increments so far: their exact sum equals the
    # exact sum of every increment, so fsum(partials) == fsum(increments)
    # while each step stays O(len(partials)) instead of O(t).
    effort_partials: list[float] = []
    transition_time_h: float | None = 0.0 if x0 <= xc else None

    for t in range(horizon):
        prev_theta = cum_theta[-1]
        d_theta = q_th[t] * dt_h * effort_per_mwh
        _add_to_partials(effort_partials, d_theta)
        next_theta = math.fsum(effort_partials)
        cum_theta.append(next_theta)

        x_next = _moisture_at_effort(
            theta=next_theta,
            initial_moisture=x0,
            critical_moisture=xc,
            equilibrium_moisture=xeq,
            page_exponent_n=n_exp,
        )
        moisture.append(x_next)
        prod_temps.append(amb_temp[t] + r_th * q_th[t])

        if d_theta <= 0.0:
            regimes.append("idle")
        elif prev_theta < theta_c and next_theta > theta_c:
            regimes.append("transition")
            if transition_time_h is None and q_th[t] > 0.0:
                rc = q_th[t] * effort_per_mwh
                transition_time_h = t * dt_h + (theta_c - prev_theta) / rc
        elif next_theta <= theta_c:
            regimes.append("constant_rate")
            if next_theta == theta_c and transition_time_h is None:
                transition_time_h = (t + 1) * dt_h
        else:
            regimes.append("falling_rate")

    total_th_mwh = math.fsum(q * dt_h for q in q_th)
    return {
        "moisture_profile": moisture,
        "regime_per_step": regimes,
        "cumulative_drying_effort": cum_theta,
        "product_temp_c": prod_temps,
        "max_product_temp_c": max(prod_temps),
        "final_moisture": moisture[-1],
        "water_removed_tonnes": dry_mass * (x0 - moisture[-1]),
        "total_thermal_energy_mwh": total_th_mwh,
        "critical_transition_time_h": transition_time_h,
    }


@dataclass(frozen=True)
class _KilnInputs:
    horizon: int
    dt_h: float
    elec_prices: list[float]
    gas_prices: list[float]
    dry_mass: float
    x0: float
    xc: float
    xeq: float
    x_target: float
    x_min_final: float | None
    page_n: float
    latent_heat: float
    evap_eff: float
    e_max_th_mw: list[float]
    e_cop: list[float]
    g_max_th_mw: list[float]
    gas_eff: float
    u_min_mwh: list[float]
    u_max_mwh: list[float]
    e_max_mwh: list[float]
    g_max_mwh: list[float]
    c_th_e: list[float]
    c_th_g: list[float]
    amb_temp_c: list[float]
    max_temp_c: float
    r_th: float
    e_req_mwh: float
    e_hi_mwh: float | None
    grid_ef: list[float]
    gas_ef: float
    baseline_fuel_mode: str


def _parse_kiln_inputs(params: dict[str, Any]) -> _KilnInputs:
    elec_prices = _extract_prices(params, "electricity_prices_eur_per_mwh")
    horizon = len(elec_prices)
    dt_h = _require_finite_float("dt_h", params.get("dt_h", _DEFAULT_DT_H))
    if dt_h <= 0.0:
        raise ValueError(f"dt_h must be > 0, got {dt_h}")

    if "gas_prices_eur_per_mwh" not in params:
        raise ValueError("gas_prices_eur_per_mwh is required")
    gas_prices = _as_series(
        "gas_prices_eur_per_mwh", params["gas_prices_eur_per_mwh"], horizon
    )

    dry_mass = _require_finite_float(
        "dry_mass_tonnes",
        params.get("dry_mass_tonnes", _DEFAULT_KILN_DRY_MASS_TONNES),
    )
    x0 = _require_finite_float(
        "initial_moisture",
        params.get("initial_moisture", _DEFAULT_KILN_INITIAL_MOISTURE),
    )
    xc = _require_finite_float(
        "critical_moisture",
        params.get("critical_moisture", _DEFAULT_KILN_CRITICAL_MOISTURE),
    )
    xeq = _require_finite_float(
        "equilibrium_moisture",
        params.get("equilibrium_moisture", _DEFAULT_KILN_EQ_MOISTURE),
    )
    x_target = _require_finite_float(
        "target_final_moisture",
        params.get("target_final_moisture", _DEFAULT_KILN_TARGET_MOISTURE),
    )
    page_n = _require_finite_float(
        "page_exponent_n", params.get("page_exponent_n", _DEFAULT_KILN_PAGE_N)
    )
    latent_heat = _require_finite_float(
        "latent_heat_mwh_per_tonne",
        params.get(
            "latent_heat_mwh_per_tonne", _DEFAULT_KILN_LATENT_HEAT_MWH_PER_TONNE
        ),
    )
    evap_eff = _require_finite_float(
        "evaporation_efficiency",
        params.get("evaporation_efficiency", _DEFAULT_KILN_EVAP_EFFICIENCY),
    )

    e_req_mwh = required_kiln_thermal_energy_mwh(
        dry_mass_tonnes=dry_mass,
        initial_moisture=x0,
        critical_moisture=xc,
        equilibrium_moisture=xeq,
        target_final_moisture=x_target,
        page_exponent_n=page_n,
        latent_heat_mwh_per_tonne=latent_heat,
        evaporation_efficiency=evap_eff,
    )

    raw_x_min = params.get("min_final_moisture")
    x_min_final: float | None = None
    e_hi_mwh: float | None = None
    if raw_x_min is not None:
        x_min_final = _require_finite_float("min_final_moisture", raw_x_min)
        if x_min_final <= xeq or x_min_final > x_target:
            raise ValueError(
                f"min_final_moisture ({x_min_final}) must satisfy "
                f"equilibrium_moisture ({xeq}) < min_final_moisture <= "
                f"target_final_moisture ({x_target})"
            )
        e_hi_mwh = required_kiln_thermal_energy_mwh(
            dry_mass_tonnes=dry_mass,
            initial_moisture=x0,
            critical_moisture=xc,
            equilibrium_moisture=xeq,
            target_final_moisture=x_min_final,
            page_exponent_n=page_n,
            latent_heat_mwh_per_tonne=latent_heat,
            evaporation_efficiency=evap_eff,
        )

    e_max_th_mw = _as_series(
        "electric_max_thermal_mw",
        params.get("electric_max_thermal_mw", _DEFAULT_KILN_ELECTRIC_MAX_TH_MW),
        horizon,
        min_value=0.0,
    )
    e_cop = _as_series(
        "electric_cop",
        params.get("electric_cop", _DEFAULT_KILN_ELECTRIC_COP),
        horizon,
        strictly_positive=True,
    )
    g_max_th_mw = _as_series(
        "gas_max_thermal_mw",
        params.get("gas_max_thermal_mw", _DEFAULT_KILN_GAS_MAX_TH_MW),
        horizon,
        min_value=0.0,
    )
    gas_eff = _require_finite_float(
        "gas_efficiency", params.get("gas_efficiency", _DEFAULT_KILN_GAS_EFFICIENCY)
    )
    if gas_eff <= 0.0 or gas_eff > 1.0:
        raise ValueError(f"gas_efficiency must be in (0, 1], got {gas_eff}")

    kiln_min_mw = _as_series(
        "kiln_min_thermal_mw",
        params.get("kiln_min_thermal_mw", 0.0),
        horizon,
        min_value=0.0,
    )
    raw_kmax = params.get("kiln_max_thermal_mw")
    kiln_cap_mw: list[float] | None = (
        None
        if raw_kmax is None
        else _as_series("kiln_max_thermal_mw", raw_kmax, horizon, min_value=0.0)
    )

    amb_temp_c = _as_series(
        "ambient_temp_c",
        params.get("ambient_temp_c", _DEFAULT_KILN_AMBIENT_TEMP_C),
        horizon,
    )
    max_temp_c = _require_finite_float(
        "max_product_temp_c",
        params.get("max_product_temp_c", _DEFAULT_KILN_MAX_TEMP_C),
    )
    r_th = _require_finite_float(
        "thermal_resistance_c_per_mw",
        params.get(
            "thermal_resistance_c_per_mw", _DEFAULT_KILN_THERMAL_RESISTANCE_C_PER_MW
        ),
    )
    if r_th <= 0.0:
        raise ValueError(f"thermal_resistance_c_per_mw must be > 0, got {r_th}")

    u_min_mwh: list[float] = []
    u_max_mwh: list[float] = []
    e_max_mwh: list[float] = []
    g_max_mwh: list[float] = []
    c_th_e: list[float] = []
    c_th_g: list[float] = []
    for t in range(horizon):
        temp_cap_mw = (max_temp_c - amb_temp_c[t]) / r_th
        if temp_cap_mw < -_FEAS_ABS_TOL:
            raise ValueError(
                f"ambient_temp_c[{t}] ({amb_temp_c[t]}) exceeds max_product_temp_c ({max_temp_c})"
            )
        temp_cap_mw = max(0.0, temp_cap_mw)
        total_cap_mw = min(e_max_th_mw[t] + g_max_th_mw[t], temp_cap_mw)
        if kiln_cap_mw is not None:
            total_cap_mw = min(total_cap_mw, kiln_cap_mw[t])
        if kiln_min_mw[t] > total_cap_mw + _FEAS_ABS_TOL:
            raise ValueError(
                f"Infeasible kiln thermal bounds at step {t}: "
                f"min={kiln_min_mw[t]:.6g} MW > max={total_cap_mw:.6g} MW"
            )
        u_min_mwh.append(kiln_min_mw[t] * dt_h)
        u_max_mwh.append(max(kiln_min_mw[t], total_cap_mw) * dt_h)
        e_max_mwh.append(min(e_max_th_mw[t], total_cap_mw) * dt_h)
        g_max_mwh.append(min(g_max_th_mw[t], total_cap_mw) * dt_h)
        c_th_e.append(elec_prices[t] / e_cop[t])
        c_th_g.append(gas_prices[t] / gas_eff)

    grid_ef = _as_series(
        "grid_emission_factor_tco2_per_mwh",
        params.get(
            "grid_emission_factor_tco2_per_mwh", _DEFAULT_GRID_EMISSION_TCO2_PER_MWH
        ),
        horizon,
        min_value=0.0,
    )
    gas_ef = _require_finite_float(
        "gas_emission_factor_tco2_per_mwh",
        params.get(
            "gas_emission_factor_tco2_per_mwh", _DEFAULT_GAS_EMISSION_TCO2_PER_MWH
        ),
    )
    if gas_ef < 0.0:
        raise ValueError(f"gas_emission_factor_tco2_per_mwh must be >= 0, got {gas_ef}")

    baseline_fuel_mode = str(params.get("baseline_fuel_mode", "gas_first"))
    if baseline_fuel_mode not in ("gas_first", "electric_first"):
        raise ValueError(
            f"baseline_fuel_mode must be 'gas_first' or 'electric_first', got {baseline_fuel_mode!r}"
        )

    return _KilnInputs(
        horizon=horizon,
        dt_h=dt_h,
        elec_prices=elec_prices,
        gas_prices=gas_prices,
        dry_mass=dry_mass,
        x0=x0,
        xc=xc,
        xeq=xeq,
        x_target=x_target,
        x_min_final=x_min_final,
        page_n=page_n,
        latent_heat=latent_heat,
        evap_eff=evap_eff,
        e_max_th_mw=e_max_th_mw,
        e_cop=e_cop,
        g_max_th_mw=g_max_th_mw,
        gas_eff=gas_eff,
        u_min_mwh=u_min_mwh,
        u_max_mwh=u_max_mwh,
        e_max_mwh=e_max_mwh,
        g_max_mwh=g_max_mwh,
        c_th_e=c_th_e,
        c_th_g=c_th_g,
        amb_temp_c=amb_temp_c,
        max_temp_c=max_temp_c,
        r_th=r_th,
        e_req_mwh=e_req_mwh,
        e_hi_mwh=e_hi_mwh,
        grid_ef=grid_ef,
        gas_ef=gas_ef,
        baseline_fuel_mode=baseline_fuel_mode,
    )


def _solve_kiln_merit_order(
    inp: _KilnInputs,
    e_cap_override_mwh: Sequence[float] | None = None,
) -> tuple[list[float], list[float]]:
    """Exact O(T log T) merit-order solver for standalone hybrid kiln scheduling.

    Returns ``(q_e_mw, q_g_mw)`` in MW_th.
    """
    horizon = inp.horizon
    e_caps = inp.e_max_mwh if e_cap_override_mwh is None else e_cap_override_mwh
    u_max_eff = [
        min(inp.u_max_mwh[t], e_caps[t] + inp.g_max_mwh[t]) for t in range(horizon)
    ]

    total_min = math.fsum(inp.u_min_mwh)
    total_max = math.fsum(u_max_eff)
    tol = _FEAS_REL_TOL * max(1.0, inp.e_req_mwh, total_max)
    if total_max < inp.e_req_mwh - tol:
        raise ValueError(
            f"Infeasible drying batch: max deliverable thermal energy ({total_max:.6g} MWh) "
            f"< required ({inp.e_req_mwh:.6g} MWh)"
        )
    if inp.e_hi_mwh is not None and total_min > inp.e_hi_mwh + tol:
        raise ValueError(
            f"Infeasible drying batch: min forced thermal energy ({total_min:.6g} MWh) "
            f"> max allowed for min_final_moisture ({inp.e_hi_mwh:.6g} MWh)"
        )

    e_alloc = [0.0] * horizon
    g_alloc = [0.0] * horizon
    # Pool of dispatchable tranches: (marginal_cost_eur_per_mwh_th, capacity_mwh, t, is_electric)
    tranches: list[tuple[float, float, int, bool]] = []

    for t in range(horizon):
        if inp.u_min_mwh[t] > u_max_eff[t] + tol:
            raise ValueError(
                f"Infeasible kiln step {t}: u_min ({inp.u_min_mwh[t]:.6g}) > u_max ({u_max_eff[t]:.6g})"
            )
        e_cap = e_caps[t]
        g_cap = inp.g_max_mwh[t]
        u_lo = inp.u_min_mwh[t]
        u_hi = max(u_lo, u_max_eff[t])

        # Determine cheap-first fuel order in step t
        e_first = inp.c_th_e[t] <= inp.c_th_g[t]
        if e_first:
            first_cap, second_cap = e_cap, g_cap
            first_cost, second_cost = inp.c_th_e[t], inp.c_th_g[t]
            first_is_e = True
        else:
            first_cap, second_cap = g_cap, e_cap
            first_cost, second_cost = inp.c_th_g[t], inp.c_th_e[t]
            first_is_e = False

        # Allocate mandatory u_lo from cheaper source first
        use1_lo = min(u_lo, first_cap)
        use2_lo = max(0.0, u_lo - use1_lo)
        if first_is_e:
            e_alloc[t] = use1_lo
            g_alloc[t] = use2_lo
        else:
            g_alloc[t] = use1_lo
            e_alloc[t] = use2_lo

        # Remaining headroom in [u_lo, u_hi] splits into at most 2 tranches
        rem_step = max(0.0, u_hi - u_lo)
        rem_first = min(rem_step, max(0.0, first_cap - use1_lo))
        if rem_first > 0.0:
            tranches.append((first_cost, rem_first, t, first_is_e))
        rem_second = min(max(0.0, rem_step - rem_first), max(0.0, second_cap - use2_lo))
        if rem_second > 0.0:
            tranches.append((second_cost, rem_second, t, not first_is_e))

    tranches.sort(key=lambda item: (item[0], item[2], 0 if item[3] else 1))

    energy_cur = total_min
    target_lo = inp.e_req_mwh
    target_hi = total_max if inp.e_hi_mwh is None else min(total_max, inp.e_hi_mwh)

    for cost, cap, t, is_e in tranches:
        if energy_cur < target_lo:
            take = min(cap, target_lo - energy_cur)
            if is_e:
                e_alloc[t] += take
            else:
                g_alloc[t] += take
            energy_cur += take
            cap -= take
        if cap > 0.0 and cost < 0.0 and energy_cur < target_hi:
            take = min(cap, target_hi - energy_cur)
            if is_e:
                e_alloc[t] += take
            else:
                g_alloc[t] += take
            energy_cur += take

    inv_dt = 1.0 / inp.dt_h
    return [v * inv_dt for v in e_alloc], [v * inv_dt for v in g_alloc]


def _rollout_kiln_baseline(
    inp: _KilnInputs,
    e_cap_override_mwh: Sequence[float] | None = None,
) -> tuple[list[float], list[float]]:
    """Uniform-power (water-filled to caps) baseline using configured fuel priority."""
    horizon = inp.horizon
    e_caps = inp.e_max_mwh if e_cap_override_mwh is None else e_cap_override_mwh
    u_max_eff = [
        min(inp.u_max_mwh[t], e_caps[t] + inp.g_max_mwh[t]) for t in range(horizon)
    ]
    total_min = math.fsum(inp.u_min_mwh)
    target_e = max(total_min, inp.e_req_mwh)
    if inp.e_hi_mwh is not None:
        target_e = min(target_e, inp.e_hi_mwh)

    # Water-fill uniformly across steps within [u_min, u_max_eff] to deliver target_e
    u_alloc = list(inp.u_min_mwh)
    rem = max(0.0, target_e - total_min)
    active = [t for t in range(horizon) if u_max_eff[t] > u_alloc[t]]
    while rem > 1e-13 and active:
        share = rem / len(active)
        next_active: list[int] = []
        used_parts: list[float] = []
        for t in active:
            headroom = u_max_eff[t] - u_alloc[t]
            if headroom <= share:
                u_alloc[t] = u_max_eff[t]
                used_parts.append(headroom)
            else:
                u_alloc[t] += share
                used_parts.append(share)
                next_active.append(t)
        used = math.fsum(used_parts)
        rem = max(0.0, rem - used)
        if used <= 0.0:
            break
        active = next_active

    e_alloc: list[float] = []
    g_alloc: list[float] = []
    gas_first = inp.baseline_fuel_mode == "gas_first"
    for t in range(horizon):
        u_t = u_alloc[t]
        if gas_first:
            g_t = min(u_t, inp.g_max_mwh[t])
            e_t = min(max(0.0, u_t - g_t), e_caps[t])
        else:
            e_t = min(u_t, e_caps[t])
            g_t = min(max(0.0, u_t - e_t), inp.g_max_mwh[t])
        e_alloc.append(e_t)
        g_alloc.append(g_t)

    inv_dt = 1.0 / inp.dt_h
    return [v * inv_dt for v in e_alloc], [v * inv_dt for v in g_alloc]


def _summarize_kiln_dispatch(
    inp: _KilnInputs,
    q_e_mw: Sequence[float],
    q_g_mw: Sequence[float],
) -> dict[str, Any]:
    horizon = inp.horizon
    dt_h = inp.dt_h
    q_tot_mw = [q_e_mw[t] + q_g_mw[t] for t in range(horizon)]
    p_elec_mw = [q_e_mw[t] / inp.e_cop[t] for t in range(horizon)]
    p_gas_mw = [q_g_mw[t] / inp.gas_eff for t in range(horizon)]

    elec_mwh_list = [p_elec_mw[t] * dt_h for t in range(horizon)]
    gas_mwh_list = [p_gas_mw[t] * dt_h for t in range(horizon)]
    elec_cost_eur = math.fsum(
        inp.elec_prices[t] * elec_mwh_list[t] for t in range(horizon)
    )
    gas_cost_eur = math.fsum(
        inp.gas_prices[t] * gas_mwh_list[t] for t in range(horizon)
    )
    co2_elec = math.fsum(inp.grid_ef[t] * elec_mwh_list[t] for t in range(horizon))
    co2_gas = math.fsum(inp.gas_ef * gas_mwh_list[t] for t in range(horizon))

    sim = simulate_kiln_moisture_kinetics(
        {
            "thermal_power_mw": q_tot_mw,
            "dt_h": dt_h,
            "dry_mass_tonnes": inp.dry_mass,
            "initial_moisture": inp.x0,
            "critical_moisture": inp.xc,
            "equilibrium_moisture": inp.xeq,
            "page_exponent_n": inp.page_n,
            "latent_heat_mwh_per_tonne": inp.latent_heat,
            "evaporation_efficiency": inp.evap_eff,
            "ambient_temp_c": inp.amb_temp_c,
            "thermal_resistance_c_per_mw": inp.r_th,
        }
    )

    return {
        "electric_thermal_mw": list(q_e_mw),
        "gas_thermal_mw": list(q_g_mw),
        "total_thermal_mw": q_tot_mw,
        "electric_power_mw": p_elec_mw,
        "gas_fuel_mw": p_gas_mw,
        "moisture_profile": sim["moisture_profile"],
        "regime_per_step": sim["regime_per_step"],
        "product_temp_c": sim["product_temp_c"],
        "final_moisture": sim["final_moisture"],
        "max_product_temp_c": sim["max_product_temp_c"],
        "water_removed_tonnes": sim["water_removed_tonnes"],
        "critical_transition_time_h": sim["critical_transition_time_h"],
        "total_thermal_mwh": sim["total_thermal_energy_mwh"],
        "total_electricity_mwh": math.fsum(elec_mwh_list),
        "total_gas_mwh": math.fsum(gas_mwh_list),
        "electricity_cost_eur": elec_cost_eur,
        "gas_cost_eur": gas_cost_eur,
        "total_cost_eur": elec_cost_eur + gas_cost_eur,
        "peak_electric_mw": max(p_elec_mw) if p_elec_mw else 0.0,
        "co2_tco2": co2_elec + co2_gas,
    }


def optimize_drying_kiln(params: dict[str, Any]) -> dict[str, Any]:
    """Optimize hybrid electric-IR/heat-pump + gas-burner drying kiln batch schedule."""
    inp = _parse_kiln_inputs(params)
    q_e_opt, q_g_opt = _solve_kiln_merit_order(inp)
    q_e_base, q_g_base = _rollout_kiln_baseline(inp)

    opt_summary = _summarize_kiln_dispatch(inp, q_e_opt, q_g_opt)
    base_summary = _summarize_kiln_dispatch(inp, q_e_base, q_g_base)

    opt_cost = opt_summary["total_cost_eur"]
    base_cost = base_summary["total_cost_eur"]
    savings_eur = base_cost - opt_cost
    savings_pct = (
        (savings_eur / abs(base_cost)) * 100.0 if abs(base_cost) > 1e-12 else 0.0
    )

    moisture_ok = opt_summary["final_moisture"] <= inp.x_target + 1e-9
    if inp.x_min_final is not None:
        moisture_ok = moisture_ok and (
            opt_summary["final_moisture"] >= inp.x_min_final - 1e-9
        )
    temp_ok = opt_summary["max_product_temp_c"] <= inp.max_temp_c + 1e-9

    return {
        "status": "optimal",
        "horizon_steps": inp.horizon,
        "dt_h": inp.dt_h,
        "required_thermal_energy_mwh": inp.e_req_mwh,
        "max_allowed_thermal_energy_mwh": inp.e_hi_mwh,
        "optimized": opt_summary,
        "baseline": base_summary,
        "kpis": {
            "optimized_cost_eur": opt_cost,
            "baseline_cost_eur": base_cost,
            "cost_savings_eur": savings_eur,
            "cost_savings_pct": savings_pct,
            "electricity_cost_delta_eur": (
                opt_summary["electricity_cost_eur"]
                - base_summary["electricity_cost_eur"]
            ),
            "gas_cost_delta_eur": (
                opt_summary["gas_cost_eur"] - base_summary["gas_cost_eur"]
            ),
            "peak_demand_reduction_kw": (
                base_summary["peak_electric_mw"] - opt_summary["peak_electric_mw"]
            )
            * 1000.0,
            "co2_abatement_tco2": (base_summary["co2_tco2"] - opt_summary["co2_tco2"]),
            "moisture_spec_met": moisture_ok,
            "temp_safety_met": temp_ok,
        },
    }


# ---------------------------------------------------------------------------
# Component 3: Co-Optimized Plant Portfolio (TMP + Kiln + Optional Feeder Cap)
# ---------------------------------------------------------------------------
def _kiln_psi_intervals(
    a_e: float,
    a_g: float,
    u_min: float,
    u_max: float,
    g_max: float,
) -> list[tuple[float, float, float]]:
    """Return non-overlapping ``(e_lo, e_hi, slope_psi)`` intervals where ``psi'(e) < 0``."""
    intervals: list[tuple[float, float, float]] = []
    if a_e >= a_g:
        if a_e < 0.0 and u_max > g_max:
            intervals.append((0.0, u_max - g_max, a_e))
        return intervals

    # a_e < a_g (electric strictly cheaper than gas)
    if a_g < 0.0:
        split = max(0.0, u_max - g_max)
        if split > 0.0:
            intervals.append((0.0, split, a_e))
        if u_max > split:
            intervals.append((split, u_max, a_e - a_g))
    elif a_e < 0.0:
        if u_min > 0.0:
            intervals.append((0.0, u_min, a_e - a_g))
        if u_max > u_min:
            intervals.append((u_min, u_max, a_e))
    else:
        if u_min > 0.0:
            intervals.append((0.0, u_min, a_e - a_g))
    return intervals


def _psi_slope_at(
    intervals: Sequence[tuple[float, float, float]], e_val: float
) -> float:
    for e_lo, e_hi, slope in intervals:
        if e_lo <= e_val <= e_hi:
            return slope
    return 0.0


def _build_coupled_step_segments(
    *,
    c_q: float,
    q_min: float,
    q_max_eff: float,
    e0_mwh: float,
    k_conv: float,
    e_cap_mwh: float,
    a_e: float,
    a_g: float,
    u_min: float,
    u_max: float,
    g_max: float,
) -> list[tuple[float, float]]:
    """Build exact convex PWL ``[(slope, width), ...]`` for ``c_q * Q + Phi_t(Q; lambda)``."""
    if q_max_eff <= q_min:
        return [(c_q, 0.0)]

    psi_ints = _kiln_psi_intervals(a_e, a_g, u_min, u_max, g_max)
    if not psi_ints or e_cap_mwh <= 0.0:
        return [(c_q, q_max_eff - q_min)]

    # Candidate Q breakpoints where e_feeder(Q) = e0 - k_conv * Q hits e_cap or a psi breakpoint
    e_breaks: list[float] = [e_cap_mwh]
    for e_lo, e_hi, _s in psi_ints:
        e_breaks.append(e_lo)
        e_breaks.append(e_hi)

    q_points: list[float] = [q_min, q_max_eff]
    for eb in e_breaks:
        qb = (e0_mwh - eb) / k_conv
        if q_min < qb < q_max_eff:
            q_points.append(qb)
    q_points.sort()

    segments: list[tuple[float, float]] = []
    for idx in range(len(q_points) - 1):
        qa = q_points[idx]
        qb = q_points[idx + 1]
        width = qb - qa
        if width <= 0.0:
            continue
        q_mid = 0.5 * (qa + qb)
        e_feeder_mid = e0_mwh - k_conv * q_mid
        if e_feeder_mid >= e_cap_mwh:
            slope = c_q
        else:
            psi_s = _psi_slope_at(psi_ints, max(0.0, e_feeder_mid))
            slope = c_q + (-psi_s) * k_conv
        if segments and segments[-1][0] == slope:
            prev_s, prev_w = segments[-1]
            segments[-1] = (prev_s, prev_w + width)
        else:
            segments.append((slope, width))

    return segments if segments else [(c_q, q_max_eff - q_min)]


def _recover_step_kiln(
    *,
    a_e: float,
    a_g: float,
    e_avail_mwh: float,
    g_max_mwh: float,
    u_min_mwh: float,
    u_max_mwh: float,
    prefer_high_energy: bool,
) -> tuple[float, float]:
    """Solve step-level 2-variable kiln LP ``min a_e * x + a_g * y`` given ``e_avail_mwh``."""
    e_cap = max(0.0, e_avail_mwh)
    g_cap = max(0.0, g_max_mwh)
    u_hi = min(u_max_mwh, e_cap + g_cap)
    u_lo = min(u_min_mwh, u_hi)

    # Order sources by ascending marginal cost; break ties in favor of electric
    if a_e <= a_g:
        first_cost, first_cap, first_is_e = a_e, e_cap, True
        second_cost, second_cap = a_g, g_cap
    else:
        first_cost, first_cap, first_is_e = a_g, g_cap, False
        second_cost, second_cap = a_e, e_cap

    use1 = min(u_lo, first_cap)
    use2 = min(max(0.0, u_lo - use1), second_cap)

    rem_u = max(0.0, u_hi - (use1 + use2))
    want1 = (first_cost <= 0.0) if prefer_high_energy else (first_cost < 0.0)
    if want1 and rem_u > 0.0:
        add1 = min(rem_u, max(0.0, first_cap - use1))
        use1 += add1
        rem_u -= add1
    want2 = (second_cost <= 0.0) if prefer_high_energy else (second_cost < 0.0)
    if want2 and rem_u > 0.0:
        add2 = min(rem_u, max(0.0, second_cap - use2))
        use2 += add2

    if first_is_e:
        return use1, use2
    return use2, use1


@dataclass(frozen=True)
class _CoupledSolution:
    q_tmp: list[float]
    s_tmp: list[float]
    q_e_mw: list[float]
    q_g_mw: list[float]
    kiln_energy_mwh: float


def _evaluate_coupled_lagrangian(
    *,
    tmp: _TMPInputs,
    kiln: _KilnInputs,
    feeder_cap_mw: Sequence[float],
    q_max_eff: Sequence[float],
    env_min: Sequence[float],
    env_max: Sequence[float],
    lam: float,
    prefer_high_energy: bool,
) -> _CoupledSolution:
    horizon = tmp.horizon
    dt_h = tmp.dt_h
    inv_dt = 1.0 / dt_h

    step_segments: list[list[tuple[float, float]]] = []
    e0_list: list[float] = []
    k_conv_list: list[float] = []
    for t in range(horizon):
        k_conv = kiln.e_cop[t] * tmp.specific_energy
        e0 = kiln.e_cop[t] * (feeder_cap_mw[t] - tmp.standby_mw) * dt_h
        e0_list.append(e0)
        k_conv_list.append(k_conv)
        step_segments.append(
            _build_coupled_step_segments(
                c_q=tmp.marginal_q_cost[t],
                q_min=tmp.q_min_adt[t],
                q_max_eff=q_max_eff[t],
                e0_mwh=e0,
                k_conv=k_conv,
                e_cap_mwh=kiln.e_max_mwh[t],
                a_e=kiln.c_th_e[t] - lam,
                a_g=kiln.c_th_g[t] - lam,
                u_min=kiln.u_min_mwh[t],
                u_max=kiln.u_max_mwh[t],
                g_max=kiln.g_max_mwh[t],
            )
        )

    # Note: lower Q_tmp leaves MORE feeder headroom for kiln electric energy
    q_tmp, s_tmp = _solve_storage_dp(
        s_init=tmp.chest_init,
        env_min=env_min,
        env_max=env_max,
        alpha=tmp.alpha,
        q_min=tmp.q_min_adt,
        q_max=q_max_eff,
        draw=tmp.draw_adt,
        step_segments=step_segments,
        include_equal_slope=not prefer_high_energy,
    )

    q_e_mw: list[float] = []
    q_g_mw: list[float] = []
    e_parts: list[float] = []
    for t in range(horizon):
        e_feeder = max(0.0, e0_list[t] - k_conv_list[t] * q_tmp[t])
        e_avail = min(kiln.e_max_mwh[t], e_feeder)
        x_mwh, y_mwh = _recover_step_kiln(
            a_e=kiln.c_th_e[t] - lam,
            a_g=kiln.c_th_g[t] - lam,
            e_avail_mwh=e_avail,
            g_max_mwh=kiln.g_max_mwh[t],
            u_min_mwh=kiln.u_min_mwh[t],
            u_max_mwh=kiln.u_max_mwh[t],
            prefer_high_energy=prefer_high_energy,
        )
        q_e_mw.append(x_mwh * inv_dt)
        q_g_mw.append(y_mwh * inv_dt)
        e_parts.append(x_mwh + y_mwh)

    return _CoupledSolution(
        q_tmp=q_tmp,
        s_tmp=s_tmp,
        q_e_mw=q_e_mw,
        q_g_mw=q_g_mw,
        kiln_energy_mwh=math.fsum(e_parts),
    )


def _convex_combine_coupled(
    sol_lo: _CoupledSolution,
    sol_hi: _CoupledSolution,
    target_energy_mwh: float,
) -> _CoupledSolution:
    e_lo = sol_lo.kiln_energy_mwh
    e_hi = sol_hi.kiln_energy_mwh
    if abs(e_hi - e_lo) <= 1e-15:
        return (
            sol_hi
            if abs(e_hi - target_energy_mwh) <= abs(e_lo - target_energy_mwh)
            else sol_lo
        )
    mu = _clip((target_energy_mwh - e_lo) / (e_hi - e_lo), 0.0, 1.0)
    one_m = 1.0 - mu
    q_tmp = [one_m * a + mu * b for a, b in zip(sol_lo.q_tmp, sol_hi.q_tmp)]
    s_tmp = [one_m * a + mu * b for a, b in zip(sol_lo.s_tmp, sol_hi.s_tmp)]
    q_e = [one_m * a + mu * b for a, b in zip(sol_lo.q_e_mw, sol_hi.q_e_mw)]
    q_g = [one_m * a + mu * b for a, b in zip(sol_lo.q_g_mw, sol_hi.q_g_mw)]
    return _CoupledSolution(
        q_tmp=q_tmp,
        s_tmp=s_tmp,
        q_e_mw=q_e,
        q_g_mw=q_g,
        kiln_energy_mwh=one_m * e_lo + mu * e_hi,
    )


def _compute_feeder_q_max_eff(
    tmp: _TMPInputs,
    kiln: _KilnInputs,
    feeder_cap_mw: Sequence[float],
) -> list[float]:
    """Tighten TMP per-step pulp upper bounds under shared feeder cap and mandatory kiln load."""
    horizon = tmp.horizon
    dt_h = tmp.dt_h
    q_max_eff: list[float] = []
    for t in range(horizon):
        e_req_step = max(0.0, kiln.u_min_mwh[t] - kiln.g_max_mwh[t])
        if kiln.e_max_mwh[t] < e_req_step - _FEAS_ABS_TOL:
            raise ValueError(
                f"Infeasible kiln mandatory thermal load at step {t}: "
                f"requires {e_req_step:.6g} MWh electric, max is {kiln.e_max_mwh[t]:.6g} MWh"
            )
        p_kiln_min_e = (e_req_step / dt_h) / kiln.e_cop[t]
        p_tmp_feeder_max = feeder_cap_mw[t] - p_kiln_min_e
        if p_tmp_feeder_max < tmp.min_load_mw[t] - _FEAS_ABS_TOL:
            raise ValueError(
                f"Infeasible shared feeder cap at step {t}: "
                f"feeder_cap={feeder_cap_mw[t]:.6g} MW < "
                f"min_tmp({tmp.min_load_mw[t]:.6g}) + min_kiln_e({p_kiln_min_e:.6g})"
            )
        q_feeder_max = (
            max(0.0, p_tmp_feeder_max - tmp.standby_mw) * dt_h / tmp.specific_energy
        )
        q_hi_t = min(tmp.q_max_adt[t], q_feeder_max)
        if q_hi_t < tmp.q_min_adt[t] - _FEAS_ABS_TOL:
            raise ValueError(f"Infeasible TMP production under feeder cap at step {t}")
        q_max_eff.append(max(tmp.q_min_adt[t], q_hi_t))
    return q_max_eff


def _coupled_primal_cost(
    tmp: _TMPInputs,
    kiln: _KilnInputs,
    sol: _CoupledSolution,
) -> float:
    """Exact net primal objective (EUR) of a coupled TMP + Kiln dispatch."""
    horizon = tmp.horizon
    dt_h = tmp.dt_h
    terms: list[float] = []
    for t in range(horizon):
        terms.append(tmp.elec_prices[t] * tmp.standby_mw * dt_h)
        terms.append(tmp.marginal_q_cost[t] * sol.q_tmp[t])
        terms.append(kiln.c_th_e[t] * sol.q_e_mw[t] * dt_h)
        terms.append(kiln.c_th_g[t] * sol.q_g_mw[t] * dt_h)
    return math.fsum(terms)


def _solve_coupled_with_feeder(
    *,
    tmp: _TMPInputs,
    kiln: _KilnInputs,
    feeder_cap_mw: Sequence[float],
) -> tuple[_CoupledSolution, float, float, list[float], list[float], list[float]]:
    """Exact Lagrangian dual bisection + convex-combination primal recovery for coupled LP.

    Returns ``(sol, lam_star, duality_gap_bound_eur, q_max_eff, env_min, env_max)``.
    """
    q_max_eff = _compute_feeder_q_max_eff(tmp, kiln, feeder_cap_mw)

    env_min, env_max = _compute_reachability_envelope(
        s_init=tmp.chest_init,
        s_min=tmp.chest_min,
        s_max=tmp.chest_max,
        s_term_min=tmp.chest_term_min,
        s_term_max=tmp.chest_term_max,
        alpha=tmp.alpha,
        q_min=tmp.q_min_adt,
        q_max=q_max_eff,
        draw=tmp.draw_adt,
    )

    e_lo_req = kiln.e_req_mwh
    e_hi_req = kiln.e_hi_mwh
    e_tol = _FEAS_REL_TOL * max(1.0, e_lo_req)

    # Unfloored tariff scale (falls back to 1.0 only when all tariffs are identically 0.0)
    raw_price_scale = max(
        max(abs(v) for v in kiln.c_th_e),
        max(abs(v) for v in kiln.c_th_g),
        max(abs(v) for v in tmp.marginal_q_cost)
        / max(1e-300, min(kiln.e_cop) * tmp.specific_energy),
    )
    price_scale = raw_price_scale if raw_price_scale > 0.0 else 1.0

    def _eval_at(lam_val: float, prefer_high: bool) -> _CoupledSolution:
        return _evaluate_coupled_lagrangian(
            tmp=tmp,
            kiln=kiln,
            feeder_cap_mw=feeder_cap_mw,
            q_max_eff=q_max_eff,
            env_min=env_min,
            env_max=env_max,
            lam=lam_val,
            prefer_high_energy=prefer_high,
        )

    def _eval_extreme(lam_val: float, *, want_max: bool) -> _CoupledSolution:
        s_a = _eval_at(lam_val, False)
        s_b = _eval_at(lam_val, True)
        if want_max:
            return s_a if s_a.kiln_energy_mwh >= s_b.kiln_energy_mwh else s_b
        return s_a if s_a.kiln_energy_mwh <= s_b.kiln_energy_mwh else s_b

    def _is_energy_feasible(sol: _CoupledSolution) -> bool:
        if sol.kiln_energy_mwh < e_lo_req - e_tol:
            return False
        if e_hi_req is not None and sol.kiln_energy_mwh > e_hi_req + e_tol:
            return False
        return True

    # Step 1: Evaluate directly at exact lam == 0.0 (zero perturbation heuristic).
    # Both sol_z0 and sol_z1 achieve the exact unconstrained minimum c^T x over P.
    sol_z0 = _eval_at(0.0, False)
    if _is_energy_feasible(sol_z0):
        return sol_z0, 0.0, 0.0, q_max_eff, env_min, env_max
    sol_z1 = _eval_at(0.0, True)
    if _is_energy_feasible(sol_z1):
        return sol_z1, 0.0, 0.0, q_max_eff, env_min, env_max

    sol_zero_min = (
        sol_z0 if sol_z0.kiln_energy_mwh <= sol_z1.kiln_energy_mwh else sol_z1
    )
    sol_zero_max = (
        sol_z0 if sol_z0.kiln_energy_mwh >= sol_z1.kiln_energy_mwh else sol_z1
    )
    # If exact lam=0 optimal vertices already straddle [e_lo_req, e_hi_req], combine directly
    if sol_zero_min.kiln_energy_mwh <= e_lo_req + e_tol and (
        sol_zero_max.kiln_energy_mwh >= e_lo_req - e_tol
    ):
        sol_comb = _convex_combine_coupled(sol_zero_min, sol_zero_max, e_lo_req)
        return sol_comb, 0.0, 0.0, q_max_eff, env_min, env_max

    # Step 2: Determine binding constraint side and bracket lam* exponentially (up to 1e150)
    lam_cap = 1e150
    if sol_zero_max.kiln_energy_mwh < e_lo_req - e_tol:
        # Case B: Lower bound E >= e_lo_req is binding -> lam* >= 0
        target_e = e_lo_req
        lam_lo = 0.0
        sol_lo = sol_zero_max
        lam_hi = price_scale
        sol_hi = _eval_extreme(lam_hi, want_max=True)
        for _ in range(300):
            if sol_hi.kiln_energy_mwh >= target_e - e_tol:
                break
            if lam_hi >= lam_cap:
                break
            lam_lo = lam_hi
            sol_lo = sol_hi
            lam_hi = min(lam_cap, lam_hi * 4.0)
            sol_hi = _eval_extreme(lam_hi, want_max=True)
        if sol_hi.kiln_energy_mwh < target_e - e_tol:
            raise ValueError(
                f"Infeasible coupled plant dispatch: max deliverable kiln thermal energy "
                f"under feeder cap ({sol_hi.kiln_energy_mwh:.6g} MWh) < required ({target_e:.6g} MWh)"
            )
    else:
        # Case C: Upper bound E <= e_hi_req is binding -> lam* <= 0
        assert e_hi_req is not None
        target_e = e_hi_req
        lam_hi = 0.0
        sol_hi = sol_zero_min
        lam_lo = -price_scale
        sol_lo = _eval_extreme(lam_lo, want_max=False)
        for _ in range(300):
            if sol_lo.kiln_energy_mwh <= target_e + e_tol:
                break
            if -lam_lo >= lam_cap:
                break
            lam_hi = lam_lo
            sol_hi = sol_lo
            lam_lo = -min(lam_cap, -lam_lo * 4.0)
            sol_lo = _eval_extreme(lam_lo, want_max=False)
        if sol_lo.kiln_energy_mwh > target_e + e_tol:
            raise ValueError(
                f"Infeasible coupled plant dispatch: min forced kiln thermal energy "
                f"({sol_lo.kiln_energy_mwh:.6g} MWh) > max allowed ({target_e:.6g} MWh)"
            )

    # Step 3: Exact bisection down to float64 ULP (or 1e-30 * price_scale when straddling 0),
    # strictly preserving E(sol_lo) <= target_e <= E(sol_hi) at every iteration.
    zero_lam_tol = 1e-30 * price_scale
    for _ in range(160):
        gap_lam = lam_hi - lam_lo
        max_abs_lam = max(abs(lam_lo), abs(lam_hi))
        if lam_lo == 0.0 or lam_hi == 0.0:
            if gap_lam <= zero_lam_tol:
                break
        elif gap_lam <= 4.0 * math.ulp(max_abs_lam):
            break
        lam_mid = 0.5 * (lam_lo + lam_hi)
        if lam_mid == lam_lo or lam_mid == lam_hi:
            break
        sol_mid = _eval_at(lam_mid, False)
        if sol_mid.kiln_energy_mwh < target_e:
            lam_lo = lam_mid
            sol_lo = sol_mid
        else:
            lam_hi = lam_mid
            sol_hi = sol_mid

    assert sol_lo.kiln_energy_mwh <= target_e + e_tol
    assert sol_hi.kiln_energy_mwh >= target_e - e_tol

    sol_star = _convex_combine_coupled(sol_lo, sol_hi, target_e)
    lam_star = 0.5 * (lam_lo + lam_hi)

    # Honest duality gap bound from actual Lagrangian dual lower bounds at bracket endpoints:
    # D(lam) = c^T x(sol) + lam * (target_e - E(sol)) <= OPT_LP for both lam_lo and lam_hi.
    primal_star = _coupled_primal_cost(tmp, kiln, sol_star)
    dual_lo = _coupled_primal_cost(tmp, kiln, sol_lo) + lam_lo * (
        target_e - sol_lo.kiln_energy_mwh
    )
    dual_hi = _coupled_primal_cost(tmp, kiln, sol_hi) + lam_hi * (
        target_e - sol_hi.kiln_energy_mwh
    )
    dual_best = max(dual_lo, dual_hi)
    gap_bound = max(0.0, primal_star - dual_best)
    return sol_star, lam_star, gap_bound, q_max_eff, env_min, env_max


def _merge_sub_params(
    shared: dict[str, Any], sub: dict[str, Any], keys: Sequence[str]
) -> dict[str, Any]:
    merged: dict[str, Any] = dict(sub)
    for k in keys:
        if k not in merged and k in shared:
            merged[k] = shared[k]
    return merged


def optimize_industrial_plant_portfolio(params: dict[str, Any]) -> dict[str, Any]:
    """Co-optimize Paper-Mill TMP Refiner + Hybrid Drying Kiln under an optional shared feeder cap."""
    raw_tmp = params.get("tmp")
    raw_kiln = params.get("kiln")
    if not isinstance(raw_tmp, dict) or not isinstance(raw_kiln, dict):
        raise ValueError("params must contain 'tmp' and 'kiln' configuration dicts")

    shared_tmp_keys = (
        "electricity_prices_eur_per_mwh",
        "dt_h",
        "grid_emission_factor_tco2_per_mwh",
        "steam_value_eur_per_mwh_th",
        "steam_displaced_emission_factor_tco2_per_mwh_th",
    )
    shared_kiln_keys = (
        "electricity_prices_eur_per_mwh",
        "gas_prices_eur_per_mwh",
        "dt_h",
        "grid_emission_factor_tco2_per_mwh",
        "gas_emission_factor_tco2_per_mwh",
    )
    tmp_params = _merge_sub_params(params, raw_tmp, shared_tmp_keys)
    kiln_params = _merge_sub_params(params, raw_kiln, shared_kiln_keys)

    tmp_inp = _parse_tmp_inputs(tmp_params)
    kiln_inp = _parse_kiln_inputs(kiln_params)
    if tmp_inp.horizon != kiln_inp.horizon:
        raise ValueError(
            f"TMP horizon ({tmp_inp.horizon}) != Kiln horizon ({kiln_inp.horizon})"
        )
    if abs(tmp_inp.dt_h - kiln_inp.dt_h) > 1e-12:
        raise ValueError(f"TMP dt_h ({tmp_inp.dt_h}) != Kiln dt_h ({kiln_inp.dt_h})")

    horizon = tmp_inp.horizon
    dt_h = tmp_inp.dt_h

    raw_feeder = params.get("feeder_cap_mw")
    feeder_cap_mw: list[float] | None = (
        None
        if raw_feeder is None
        else _as_series("feeder_cap_mw", raw_feeder, horizon, min_value=0.0)
    )

    # First solve decoupled (always needed when feeder_cap_mw is None, and fast-path check otherwise)
    env_min_unc, env_max_unc = _compute_reachability_envelope(
        s_init=tmp_inp.chest_init,
        s_min=tmp_inp.chest_min,
        s_max=tmp_inp.chest_max,
        s_term_min=tmp_inp.chest_term_min,
        s_term_max=tmp_inp.chest_term_max,
        alpha=tmp_inp.alpha,
        q_min=tmp_inp.q_min_adt,
        q_max=tmp_inp.q_max_adt,
        draw=tmp_inp.draw_adt,
    )
    tmp_segments_unc = [
        [
            (
                tmp_inp.marginal_q_cost[t],
                max(0.0, tmp_inp.q_max_adt[t] - tmp_inp.q_min_adt[t]),
            )
        ]
        for t in range(horizon)
    ]
    q_tmp_unc, s_tmp_unc = _solve_storage_dp(
        s_init=tmp_inp.chest_init,
        env_min=env_min_unc,
        env_max=env_max_unc,
        alpha=tmp_inp.alpha,
        q_min=tmp_inp.q_min_adt,
        q_max=tmp_inp.q_max_adt,
        draw=tmp_inp.draw_adt,
        step_segments=tmp_segments_unc,
    )
    q_e_unc, q_g_unc = _solve_kiln_merit_order(kiln_inp)

    feeder_binding = False
    lam_star = 0.0
    duality_gap_bound = 0.0

    if feeder_cap_mw is None:
        q_tmp_opt, s_tmp_opt = q_tmp_unc, s_tmp_unc
        q_e_opt, q_g_opt = q_e_unc, q_g_unc
        q_max_eff = list(tmp_inp.q_max_adt)
        env_min_eff, env_max_eff = env_min_unc, env_max_unc
    else:
        # Check if decoupled optimum already respects feeder_cap_mw everywhere
        violated = False
        for t in range(horizon):
            p_tmp_t = (
                tmp_inp.standby_mw + (tmp_inp.specific_energy * q_tmp_unc[t]) / dt_h
            )
            p_kiln_t = q_e_unc[t] / kiln_inp.e_cop[t]
            if p_tmp_t + p_kiln_t > feeder_cap_mw[t] + 1e-11:
                violated = True
                break
        if not violated:
            q_tmp_opt, s_tmp_opt = q_tmp_unc, s_tmp_unc
            q_e_opt, q_g_opt = q_e_unc, q_g_unc
            q_max_eff = _compute_feeder_q_max_eff(tmp_inp, kiln_inp, feeder_cap_mw)
            env_min_eff, env_max_eff = _compute_reachability_envelope(
                s_init=tmp_inp.chest_init,
                s_min=tmp_inp.chest_min,
                s_max=tmp_inp.chest_max,
                s_term_min=tmp_inp.chest_term_min,
                s_term_max=tmp_inp.chest_term_max,
                alpha=tmp_inp.alpha,
                q_min=tmp_inp.q_min_adt,
                q_max=q_max_eff,
                draw=tmp_inp.draw_adt,
            )
        else:
            feeder_binding = True
            sol, lam_star, duality_gap_bound, q_max_eff, env_min_eff, env_max_eff = (
                _solve_coupled_with_feeder(
                    tmp=tmp_inp,
                    kiln=kiln_inp,
                    feeder_cap_mw=feeder_cap_mw,
                )
            )
            q_tmp_opt, s_tmp_opt = sol.q_tmp, sol.s_tmp
            q_e_opt, q_g_opt = sol.q_e_mw, sol.q_g_mw

    # Build unconditionally feasible coupled baseline under identical constraints
    q_tmp_base, s_tmp_base = _rollout_tmp_baseline(
        s_init=tmp_inp.chest_init,
        env_min=env_min_eff,
        env_max=env_max_eff,
        alpha=tmp_inp.alpha,
        q_min=tmp_inp.q_min_adt,
        q_max=q_max_eff,
        draw=tmp_inp.draw_adt,
    )
    if feeder_cap_mw is None:
        q_e_base, q_g_base = _rollout_kiln_baseline(kiln_inp)
    else:
        e_cap_rem_mwh: list[float] = []
        for t in range(horizon):
            p_tmp_b = (
                tmp_inp.standby_mw + (tmp_inp.specific_energy * q_tmp_base[t]) / dt_h
            )
            p_rem = max(0.0, feeder_cap_mw[t] - p_tmp_b)
            e_cap_rem_mwh.append(
                min(kiln_inp.e_max_mwh[t], p_rem * kiln_inp.e_cop[t] * dt_h)
            )

        max_kiln_e_under_base = math.fsum(
            min(kiln_inp.u_max_mwh[t], e_cap_rem_mwh[t] + kiln_inp.g_max_mwh[t])
            for t in range(horizon)
        )
        base_kiln_ok = (
            max_kiln_e_under_base
            >= kiln_inp.e_req_mwh - _FEAS_REL_TOL * max(1.0, kiln_inp.e_req_mwh)
        )
        if base_kiln_ok:
            for t in range(horizon):
                if (
                    kiln_inp.u_min_mwh[t]
                    > min(
                        kiln_inp.u_max_mwh[t], e_cap_rem_mwh[t] + kiln_inp.g_max_mwh[t]
                    )
                    + _FEAS_ABS_TOL
                ):
                    base_kiln_ok = False
                    break

        if base_kiln_ok:
            q_e_base, q_g_base = _rollout_kiln_baseline(
                kiln_inp, e_cap_override_mwh=e_cap_rem_mwh
            )
        else:
            # Tight-feeder fallback: flat-tariff (price-blind) feasible coupled dispatch
            flat_e_price = math.fsum(tmp_inp.elec_prices) / horizon
            flat_g_price = math.fsum(kiln_inp.gas_prices) / horizon
            flat_tmp_params = dict(tmp_params)
            flat_tmp_params["electricity_prices_eur_per_mwh"] = [flat_e_price] * horizon
            flat_kiln_params = dict(kiln_params)
            flat_kiln_params["electricity_prices_eur_per_mwh"] = [
                flat_e_price
            ] * horizon
            flat_kiln_params["gas_prices_eur_per_mwh"] = [flat_g_price] * horizon
            flat_sol, _l, _g, _q, _el, _eh = _solve_coupled_with_feeder(
                tmp=_parse_tmp_inputs(flat_tmp_params),
                kiln=_parse_kiln_inputs(flat_kiln_params),
                feeder_cap_mw=feeder_cap_mw,
            )
            q_tmp_base, s_tmp_base = flat_sol.q_tmp, flat_sol.s_tmp
            q_e_base, q_g_base = flat_sol.q_e_mw, flat_sol.q_g_mw

    tmp_opt = _summarize_tmp_dispatch(tmp_inp, q_tmp_opt, s_tmp_opt)
    tmp_base = _summarize_tmp_dispatch(tmp_inp, q_tmp_base, s_tmp_base)
    kiln_opt = _summarize_kiln_dispatch(kiln_inp, q_e_opt, q_g_opt)
    kiln_base = _summarize_kiln_dispatch(kiln_inp, q_e_base, q_g_base)

    # Guard against 1-ULP rounding noise when baseline is already optimal
    opt_total_cost = tmp_opt["net_cost_eur"] + kiln_opt["total_cost_eur"]
    base_total_cost = tmp_base["net_cost_eur"] + kiln_base["total_cost_eur"]
    if opt_total_cost > base_total_cost:
        diff = opt_total_cost - base_total_cost
        scale = max(1.0, abs(base_total_cost))
        if diff <= 1e-9 * scale:
            tmp_opt = tmp_base
            kiln_opt = kiln_base
            opt_total_cost = base_total_cost

    def _build_plant_summary(
        t_sum: dict[str, Any], k_sum: dict[str, Any]
    ) -> dict[str, Any]:
        tot_p = [
            t_sum["refiner_power_mw"][t] + k_sum["electric_power_mw"][t]
            for t in range(horizon)
        ]
        peak_mw = max(tot_p) if tot_p else 0.0
        max_util: float | None = None
        if feeder_cap_mw is not None:
            utils = [
                (tot_p[t] / feeder_cap_mw[t]) * 100.0 if feeder_cap_mw[t] > 0.0 else 0.0
                for t in range(horizon)
            ]
            max_util = max(utils) if utils else 0.0
        elec_cost = t_sum["electricity_cost_eur"] + k_sum["electricity_cost_eur"]
        gas_cost = k_sum["gas_cost_eur"]
        steam_val = t_sum["steam_recovery_value_eur"]
        return {
            "total_electric_power_mw": tot_p,
            "peak_electric_mw": peak_mw,
            "total_electricity_mwh": (
                t_sum["total_electricity_mwh"] + k_sum["total_electricity_mwh"]
            ),
            "total_gas_mwh": k_sum["total_gas_mwh"],
            "electricity_cost_eur": elec_cost,
            "gas_cost_eur": gas_cost,
            "steam_recovery_value_eur": steam_val,
            "total_net_cost_eur": elec_cost + gas_cost - steam_val,
            "co2_net_tco2": t_sum["co2_net_tco2"] + k_sum["co2_tco2"],
            "max_feeder_utilization_pct": max_util,
        }

    plant_opt = _build_plant_summary(tmp_opt, kiln_opt)
    plant_base = _build_plant_summary(tmp_base, kiln_base)

    opt_cost = plant_opt["total_net_cost_eur"]
    base_cost = plant_base["total_net_cost_eur"]
    savings_eur = base_cost - opt_cost
    savings_pct = (
        (savings_eur / abs(base_cost)) * 100.0 if abs(base_cost) > 1e-12 else 0.0
    )

    moisture_ok = kiln_opt["final_moisture"] <= kiln_inp.x_target + 1e-9
    if kiln_inp.x_min_final is not None:
        moisture_ok = moisture_ok and (
            kiln_opt["final_moisture"] >= kiln_inp.x_min_final - 1e-9
        )
    temp_ok = kiln_opt["max_product_temp_c"] <= kiln_inp.max_temp_c + 1e-9
    feeder_ok = True
    if feeder_cap_mw is not None:
        for t in range(horizon):
            if plant_opt["total_electric_power_mw"][t] > feeder_cap_mw[t] + 1e-7:
                feeder_ok = False
                break

    return {
        "status": "optimal",
        "horizon_steps": horizon,
        "dt_h": dt_h,
        "feeder_cap_binding": feeder_binding,
        "duality_gap_bound_eur": duality_gap_bound,
        "lagrange_multiplier_eur_per_mwh_th": lam_star,
        "tmp": {
            "optimized": tmp_opt,
            "baseline": tmp_base,
        },
        "kiln": {
            "optimized": kiln_opt,
            "baseline": kiln_base,
        },
        "plant": {
            "optimized": plant_opt,
            "baseline": plant_base,
        },
        "kpis": {
            "optimized_cost_eur": opt_cost,
            "baseline_cost_eur": base_cost,
            "cost_savings_eur": savings_eur,
            "cost_savings_pct": savings_pct,
            "electricity_cost_savings_eur": (
                plant_base["electricity_cost_eur"] - plant_opt["electricity_cost_eur"]
            ),
            "gas_cost_savings_eur": (
                plant_base["gas_cost_eur"] - plant_opt["gas_cost_eur"]
            ),
            "steam_recovery_value_eur": plant_opt["steam_recovery_value_eur"],
            "steam_recovery_value_delta_eur": (
                plant_opt["steam_recovery_value_eur"]
                - plant_base["steam_recovery_value_eur"]
            ),
            "peak_demand_reduction_kw": (
                plant_base["peak_electric_mw"] - plant_opt["peak_electric_mw"]
            )
            * 1000.0,
            "co2_abatement_tco2": (
                plant_base["co2_net_tco2"] - plant_opt["co2_net_tco2"]
            ),
            "production_quota_met": True,
            "moisture_spec_met": moisture_ok,
            "temp_safety_met": temp_ok,
            "feeder_cap_met": feeder_ok,
        },
    }
