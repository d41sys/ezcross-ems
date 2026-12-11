"""Multi-site corporate Power-to-X and 24/7 hourly Guarantee of Origin (GoO) portfolio engine.

Implements pure, side-effect-free calculations for:
1. Multi-site corporate load and contracted PPA/onsite renewable aggregation with
   EU RED III / RFNBO Delegated Act (2023/1184) bidding-zone correlation and
   additionality filtering.
2. Exact 24/7 hourly CFE, monthly transitional RFNBO, and annual volumetric GoO
   matching scores, residual-mix carbon exposure, surplus renewable volume, and
   the hourly-vs-monthly accounting greenwashing gap.
3. Unconditionally stable optimal BESS / flexible P2X temporal shifting via
   Backward Slope Trick DP and Contractive Forward Primal Rollout over a
   forward-intersected reachability envelope, guaranteed to dominate a
   feasible no-shifting baseline under identical terminal bounds.
4. RFNBO / 24/7 CFE compliance evaluation and Marginal Abatement Cost (MAC).

All functions are pure (stdlib-only, dict in / dict out, zero DB/network/I/O
side effects, ``math.fsum`` for every summation).
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS = 1.0
_DEFAULT_CARBON_PRICE_EUR_TCO2 = 0.0
_DEFAULT_GOO_SHORTFALL_PENALTY_EUR_MWH = 0.0
_DEFAULT_RESIDUAL_MIX_GCO2_KWH = 0.0
_DEFAULT_CHARGE_EFFICIENCY = 0.95
_DEFAULT_DISCHARGE_EFFICIENCY = 0.95
_DEFAULT_RETENTION_PER_STEP = 1.0
_DEFAULT_THROUGHPUT_COST_EUR_MWH = 0.0
_DEFAULT_TARGET_CFE_SCORE = 0.90

# Standard non-leap-year calendar month durations in hours (sums to 8,760 h).
_MONTH_HOURS_STANDARD: tuple[int, ...] = (
    744,
    672,
    744,
    720,
    744,
    720,
    744,
    744,
    720,
    744,
    720,
    744,
)
_HOURS_PER_STANDARD_YEAR = 8760

# Numerical stability thresholds
_MIN_COUPLED_ALPHA = 1e-300
_SCALE_RENORM_MIN = 1e-50
_SCALE_RENORM_MAX = 1e50
_BLOCK_TARGET = 64
_FEAS_TOL_SCALE = 1e-11
_SLOPE_MERGE_TOL = 1e-13
_CO2_ABATEMENT_EPS = 1e-12


# ---------------------------------------------------------------------------
# Low-level numeric & validation helpers
# ---------------------------------------------------------------------------
def _two_sum(a: float, b: float) -> tuple[float, float]:
    """Error-free transformation returning ``(s, e)`` with ``s + e == a + b``."""
    s = a + b
    v = s - a
    e = (a - (s - v)) + (b - v)
    return s, e


def _as_finite_float(value: Any, name: str) -> float:
    """Validate and coerce ``value`` to a finite float (rejecting booleans)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_nonneg_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite float >= 0."""
    out = _as_finite_float(value, name)
    if out < 0.0:
        raise ValueError(f"{name} must be >= 0, got {out}")
    return out


def _as_bool(value: Any, name: str) -> bool:
    """Validate that ``value`` is strictly a boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _as_float_series(
    value: Any,
    length: int,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    """Coerce a scalar or sequence into a validated float list of length ``length``."""
    if not isinstance(value, bool) and isinstance(value, (int, float)):
        scalar = (
            _as_nonneg_float(value, name)
            if non_negative
            else _as_finite_float(value, name)
        )
        return [scalar] * length
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a numeric sequence or scalar")
    if len(value) != length:
        raise ValueError(
            f"{name} length {len(value)} does not match horizon length {length}"
        )
    if non_negative:
        return [
            _as_nonneg_float(item, f"{name}[{idx}]") for idx, item in enumerate(value)
        ]
    return [_as_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(value)]


def _default_month_indices(horizon: int, dt_hours: float) -> list[int]:
    """Map step index ``t`` to calendar month ``1..12`` using elapsed hours."""
    cumulative_ends: list[float] = []
    acc = 0.0
    for hours in _MONTH_HOURS_STANDARD:
        acc += float(hours)
        cumulative_ends.append(acc)

    months: list[int] = []
    for t in range(horizon):
        hour_of_year = (t * dt_hours) % _HOURS_PER_STANDARD_YEAR
        m_idx = bisect_left(cumulative_ends, hour_of_year)
        if m_idx < 12 and hour_of_year >= cumulative_ends[m_idx]:
            m_idx += 1
        months.append(min(m_idx + 1, 12))
    return months


def _validate_month_indices(raw: Any, horizon: int, dt_hours: float) -> list[int]:
    """Validate optional ``month_indices`` or build standard calendar month labels."""
    if raw is None:
        return _default_month_indices(horizon, dt_hours)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise ValueError("month_indices must be a sequence of integers")
    if len(raw) != horizon:
        raise ValueError(
            f"month_indices length {len(raw)} does not match horizon length {horizon}"
        )
    out: list[int] = []
    for idx, item in enumerate(raw):
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"month_indices[{idx}] must be an int")
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Per-step convex piecewise-linear cost model (exact LP subproblem projection)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _StepCostPWL:
    """Exact convex PWL step cost ``h_t(delta_e)`` on ``[breakpoints[0], breakpoints[-1]]``."""

    breakpoints: tuple[float, ...]
    slopes: tuple[float, ...]
    net_load_mwh: float
    import_price_eur_mwh: float
    export_price_eur_mwh: float
    charge_cost_eur_mwh: float
    discharge_cost_eur_mwh: float
    c_max_mwh: float
    d_max_mwh: float
    eta_c: float
    eta_d: float


def _step_raw_cost(
    c: float,
    d: float,
    net_load_mwh: float,
    import_price: float,
    export_price: float,
    charge_cost: float,
    discharge_cost: float,
) -> float:
    """Evaluate exact per-step LP objective for ``(c, d)``."""
    g = net_load_mwh + c - d
    grid_cost = import_price * g if g >= 0.0 else export_price * g
    return math.fsum([grid_cost, charge_cost * c, discharge_cost * d])


def _build_step_cost_pwl(
    *,
    net_load_mwh: float,
    import_price_eur_mwh: float,
    export_price_eur_mwh: float,
    charge_cost_eur_mwh: float,
    discharge_cost_eur_mwh: float,
    c_max_mwh: float,
    d_max_mwh: float,
    eta_c: float,
    eta_d: float,
) -> _StepCostPWL:
    """Construct the exact convex PWL projection ``h_t(delta_e)`` via 2D vertex hull.

    For fixed ``delta_e = eta_c * c - d / eta_d``, minimizing the piecewise-linear
    convex step objective over ``(c, d) in [0, c_max] x [0, d_max]`` yields the
    lower convex hull of the images ``(delta_e(v), cost(v))`` of the box corners
    and the boundary intersections with the zero-net-flow line ``c - d = -net_load``.
    """
    candidates: list[tuple[float, float]] = [
        (0.0, 0.0),
        (c_max_mwh, 0.0),
        (0.0, d_max_mwh),
        (c_max_mwh, d_max_mwh),
    ]

    # Intersections of line c - d = -net_load_mwh with edges of [0, c_max] x [0, d_max]
    c_at_d0 = -net_load_mwh
    if 0.0 < c_at_d0 < c_max_mwh:
        candidates.append((c_at_d0, 0.0))

    d_at_c0 = net_load_mwh
    if 0.0 < d_at_c0 < d_max_mwh:
        candidates.append((0.0, d_at_c0))

    c_at_dmax = d_max_mwh - net_load_mwh
    if 0.0 < c_at_dmax < c_max_mwh:
        candidates.append((c_at_dmax, d_max_mwh))

    d_at_cmax = c_max_mwh + net_load_mwh
    if 0.0 < d_at_cmax < d_max_mwh:
        candidates.append((c_max_mwh, d_at_cmax))

    inv_eta_d = 1.0 / eta_d
    pts: list[tuple[float, float]] = []
    for c_val, d_val in candidates:
        de_val = eta_c * c_val - d_val * inv_eta_d
        cost_val = _step_raw_cost(
            c_val,
            d_val,
            net_load_mwh,
            import_price_eur_mwh,
            export_price_eur_mwh,
            charge_cost_eur_mwh,
            discharge_cost_eur_mwh,
        )
        pts.append((de_val, cost_val))

    # Sort by delta_e ascending, then cost ascending; deduplicate identical x keeping min y.
    pts.sort(key=lambda item: (item[0], item[1]))
    scale_x = max(1.0, eta_c * c_max_mwh, d_max_mwh * inv_eta_d)
    x_tol = 1e-14 * scale_x

    dedup: list[tuple[float, float]] = []
    for x_val, y_val in pts:
        if not dedup:
            dedup.append((x_val, y_val))
        elif abs(x_val - dedup[-1][0]) <= x_tol:
            if y_val < dedup[-1][1]:
                dedup[-1] = (dedup[-1][0], y_val)
        else:
            dedup.append((x_val, y_val))

    # Andrew's monotone chain for the lower convex hull
    hull: list[tuple[float, float]] = []
    for pt in dedup:
        while len(hull) >= 2:
            x0, y0 = hull[-2]
            x1, y1 = hull[-1]
            x2, y2 = pt
            # Compare slopes (y1 - y0)/(x1 - x0) vs (y2 - y1)/(x2 - x1)
            slope_prev = (y1 - y0) / (x1 - x0)
            slope_next = (y2 - y1) / (x2 - x1)
            if slope_prev >= slope_next - 1e-13 * max(
                1.0, abs(slope_prev), abs(slope_next)
            ):
                hull.pop()
            else:
                break
        hull.append(pt)

    # Pin exact theoretical domain endpoints [-d_max/eta_d, eta_c*c_max]
    lo_de = -d_max_mwh * inv_eta_d
    hi_de = eta_c * c_max_mwh
    if len(hull) == 1:
        return _StepCostPWL(
            breakpoints=(lo_de,),
            slopes=(),
            net_load_mwh=net_load_mwh,
            import_price_eur_mwh=import_price_eur_mwh,
            export_price_eur_mwh=export_price_eur_mwh,
            charge_cost_eur_mwh=charge_cost_eur_mwh,
            discharge_cost_eur_mwh=discharge_cost_eur_mwh,
            c_max_mwh=c_max_mwh,
            d_max_mwh=d_max_mwh,
            eta_c=eta_c,
            eta_d=eta_d,
        )

    bp_list = [pt[0] for pt in hull]
    bp_list[0] = lo_de
    bp_list[-1] = hi_de
    slope_list: list[float] = []
    for idx in range(len(hull) - 1):
        dx = bp_list[idx + 1] - bp_list[idx]
        dy = hull[idx + 1][1] - hull[idx][1]
        slope_list.append(dy / dx)

    return _StepCostPWL(
        breakpoints=tuple(bp_list),
        slopes=tuple(slope_list),
        net_load_mwh=net_load_mwh,
        import_price_eur_mwh=import_price_eur_mwh,
        export_price_eur_mwh=export_price_eur_mwh,
        charge_cost_eur_mwh=charge_cost_eur_mwh,
        discharge_cost_eur_mwh=discharge_cost_eur_mwh,
        c_max_mwh=c_max_mwh,
        d_max_mwh=d_max_mwh,
        eta_c=eta_c,
        eta_d=eta_d,
    )


def _recover_step_primal(
    step: _StepCostPWL, delta_e: float
) -> tuple[float, float, float]:
    """Recover exact optimal ``(charge_mwh, discharge_mwh, cost_eur)`` for ``delta_e``."""
    inv_eta_d = 1.0 / step.eta_d
    lo_de = -step.d_max_mwh * inv_eta_d
    hi_de = step.eta_c * step.c_max_mwh
    de = min(hi_de, max(lo_de, delta_e))

    d_min = max(0.0, -step.eta_d * de)
    d_max = min(step.d_max_mwh, step.eta_d * (step.eta_c * step.c_max_mwh - de))
    if d_max < d_min:
        d_mid = 0.5 * (d_min + d_max)
        d_min = d_mid
        d_max = d_mid

    cand_d: list[float] = [d_min]
    if d_max > d_min:
        cand_d.append(d_max)
        rho = 1.0 / (step.eta_c * step.eta_d)
        if rho > 1.0 + 1e-15:
            d_zero = (-step.net_load_mwh - de / step.eta_c) / (rho - 1.0)
            if d_min < d_zero < d_max:
                cand_d.append(d_zero)

    # Evaluate candidates; on exact cost ties prefer smallest d (least cycling).
    cand_d.sort()
    best_c = 0.0
    best_d = cand_d[0]
    best_cost: float | None = None
    for d_val in cand_d:
        c_raw = (de + d_val * inv_eta_d) / step.eta_c
        c_val = min(step.c_max_mwh, max(0.0, c_raw))
        cost_val = _step_raw_cost(
            c_val,
            d_val,
            step.net_load_mwh,
            step.import_price_eur_mwh,
            step.export_price_eur_mwh,
            step.charge_cost_eur_mwh,
            step.discharge_cost_eur_mwh,
        )
        if best_cost is None or cost_val < best_cost - 1e-14 * max(1.0, abs(best_cost)):
            best_cost = cost_val
            best_c = c_val
            best_d = d_val

    assert best_cost is not None
    return best_c, best_d, best_cost


def _minimize_step_pwl(step: _StepCostPWL, lo_de: float, hi_de: float) -> float:
    """Return exact minimizer of ``h_t(delta_e)`` over ``[lo_de, hi_de]``."""
    if not step.slopes or hi_de <= lo_de:
        return 0.5 * (lo_de + hi_de)
    # Find first segment whose slope >= 0; its left breakpoint is the unconstrained min.
    idx = bisect_left(step.slopes, 0.0)
    opt_de = step.breakpoints[idx]
    return min(hi_de, max(lo_de, opt_de))


# ---------------------------------------------------------------------------
# Unconditionally stable Slope Trick container (2-level chunked sorted list)
# ---------------------------------------------------------------------------
class _ConvexPWL:
    """Chunked sorted-segment convex PWL function with renormalized lazy scaling.

    Each stored segment ``(raw_slope, raw_width)`` represents an actual segment
    with slope ``slope_scale * raw_slope`` and width ``width_scale * raw_width``.
    Scaling by ``alpha in (0, 1]`` is contractive on slopes and renormalizes
    whenever ``slope_scale < 1e-50`` or ``width_scale > 1e50``, preventing both
    slope overflow to ``±inf`` and ``0.0 * inf`` pathologies.
    """

    __slots__ = (
        "_blocks_s",
        "_blocks_w",
        "_block_max_s",
        "_block_sum_w",
        "_slope_scale",
        "_width_scale",
    )

    def __init__(self, initial_width: float) -> None:
        self._blocks_s: list[list[float]] = []
        self._blocks_w: list[list[float]] = []
        self._block_max_s: list[float] = []
        self._block_sum_w: list[float] = []
        self._slope_scale: float = 1.0
        self._width_scale: float = 1.0
        if initial_width > 0.0:
            self._blocks_s.append([0.0])
            self._blocks_w.append([initial_width])
            self._block_max_s.append(0.0)
            self._block_sum_w.append(initial_width)

    def _clear(self) -> None:
        self._blocks_s.clear()
        self._blocks_w.clear()
        self._block_max_s.clear()
        self._block_sum_w.clear()

    def total_width(self) -> float:
        """Exact total domain width in current actual coordinates."""
        return (
            math.fsum(self._block_sum_w) * self._width_scale
            if self._block_sum_w
            else 0.0
        )

    def _materialize(
        self, extra_slope_mult: float = 1.0, extra_width_div: float = 1.0
    ) -> None:
        """Fold lazy scales into segment arrays and merge adjacent equal slopes."""
        s_mult = self._slope_scale * extra_slope_mult
        w_mult = self._width_scale / extra_width_div

        new_blocks_s: list[list[float]] = []
        new_blocks_w: list[list[float]] = []
        new_max_s: list[float] = []
        new_sum_w: list[float] = []

        cur_s: list[float] = []
        cur_w: list[float] = []

        for bs, bw in zip(self._blocks_s, self._blocks_w, strict=True):
            for rs, rw in zip(bs, bw, strict=True):
                act_s = rs * s_mult
                act_w = rw * w_mult
                if act_w <= 0.0:
                    continue
                if cur_s and abs(act_s - cur_s[-1]) <= _SLOPE_MERGE_TOL * max(
                    1.0, abs(act_s), abs(cur_s[-1])
                ):
                    cur_w[-1] += act_w
                else:
                    cur_s.append(act_s)
                    cur_w.append(act_w)
                    if len(cur_s) >= _BLOCK_TARGET:
                        new_blocks_s.append(cur_s)
                        new_blocks_w.append(cur_w)
                        new_max_s.append(cur_s[-1])
                        new_sum_w.append(math.fsum(cur_w))
                        cur_s = []
                        cur_w = []

        if cur_s:
            new_blocks_s.append(cur_s)
            new_blocks_w.append(cur_w)
            new_max_s.append(cur_s[-1])
            new_sum_w.append(math.fsum(cur_w))

        self._blocks_s = new_blocks_s
        self._blocks_w = new_blocks_w
        self._block_max_s = new_max_s
        self._block_sum_w = new_sum_w
        self._slope_scale = 1.0
        self._width_scale = 1.0

    def query_prefix_width(self, target_slope: float) -> float:
        """Return total width of all segments with actual slope ``< target_slope``."""
        if not self._blocks_s:
            return 0.0
        raw_target = target_slope / self._slope_scale
        bi = bisect_left(self._block_max_s, raw_target)
        if bi >= len(self._blocks_s):
            return math.fsum(self._block_sum_w) * self._width_scale

        prefix_parts = self._block_sum_w[:bi]
        bs = self._blocks_s[bi]
        bw = self._blocks_w[bi]
        idx = bisect_left(bs, raw_target)
        if idx > 0:
            prefix_parts.append(math.fsum(bw[:idx]))
        return math.fsum(prefix_parts) * self._width_scale

    def insert_segment(self, slope: float, width: float) -> None:
        """Insert a segment of actual ``(slope, width)`` into sorted order."""
        if width <= 0.0:
            return
        raw_s = slope / self._slope_scale
        raw_w = width / self._width_scale
        if not self._blocks_s:
            self._blocks_s.append([raw_s])
            self._blocks_w.append([raw_w])
            self._block_max_s.append(raw_s)
            self._block_sum_w.append(raw_w)
            return

        bi = bisect_left(self._block_max_s, raw_s)
        if bi >= len(self._blocks_s):
            bi = len(self._blocks_s) - 1

        bs = self._blocks_s[bi]
        bw = self._blocks_w[bi]
        idx = bisect_left(bs, raw_s)
        tol = _SLOPE_MERGE_TOL * max(1.0, abs(raw_s))

        if idx < len(bs) and abs(bs[idx] - raw_s) <= tol:
            bw[idx] += raw_w
        elif idx > 0 and abs(bs[idx - 1] - raw_s) <= tol:
            bw[idx - 1] += raw_w
        else:
            bs.insert(idx, raw_s)
            bw.insert(idx, raw_w)

        self._block_max_s[bi] = bs[-1]
        self._block_sum_w[bi] = math.fsum(bw)

        if len(bs) > 2 * _BLOCK_TARGET:
            mid = len(bs) // 2
            left_s, right_s = bs[:mid], bs[mid:]
            left_w, right_w = bw[:mid], bw[mid:]
            self._blocks_s[bi] = left_s
            self._blocks_w[bi] = left_w
            self._block_max_s[bi] = left_s[-1]
            self._block_sum_w[bi] = math.fsum(left_w)
            self._blocks_s.insert(bi + 1, right_s)
            self._blocks_w.insert(bi + 1, right_w)
            self._block_max_s.insert(bi + 1, right_s[-1])
            self._block_sum_w.insert(bi + 1, math.fsum(right_w))

    def _trim_left_compensated(self, y_lo: float, y_raw_lo: float) -> None:
        """Trim left tail from ``y_raw_lo`` to ``y_lo`` using 106-bit TwoSum precision."""
        rem_hi, rem_lo = _two_sum(-y_raw_lo, y_lo)
        if rem_hi + rem_lo <= 0.0 or not self._blocks_s:
            return

        w_scale = self._width_scale
        drop_blocks = 0
        n_blocks = len(self._blocks_s)

        while drop_blocks < n_blocks:
            bw_act = self._block_sum_w[drop_blocks] * w_scale
            if bw_act <= rem_hi + rem_lo:
                s1, e1 = _two_sum(rem_hi, -bw_act)
                rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
                drop_blocks += 1
            else:
                break

        if drop_blocks > 0:
            del self._blocks_s[:drop_blocks]
            del self._blocks_w[:drop_blocks]
            del self._block_max_s[:drop_blocks]
            del self._block_sum_w[:drop_blocks]

        if not self._blocks_s:
            return

        rem = rem_hi + rem_lo
        if rem <= 0.0:
            return

        bs = self._blocks_s[0]
        bw = self._blocks_w[0]
        drop_segs = 0
        n_segs = len(bs)
        while drop_segs < n_segs:
            sw_act = bw[drop_segs] * w_scale
            if sw_act <= rem_hi + rem_lo:
                s1, e1 = _two_sum(rem_hi, -sw_act)
                rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
                drop_segs += 1
            else:
                rem = rem_hi + rem_lo
                if rem > 0.0:
                    bw[drop_segs] = max(0.0, (sw_act - rem) / w_scale)
                break

        if drop_segs >= n_segs:
            del self._blocks_s[0]
            del self._blocks_w[0]
            del self._block_max_s[0]
            del self._block_sum_w[0]
        elif drop_segs > 0:
            del bs[:drop_segs]
            del bw[:drop_segs]
            self._block_max_s[0] = bs[-1]
            self._block_sum_w[0] = math.fsum(bw)
        else:
            self._block_sum_w[0] = math.fsum(bw)

    def _keep_left(self, keep_width: float) -> None:
        """Keep exact ``keep_width`` walking from the LEFT (no right-tail subtraction)."""
        raw_keep = keep_width / self._width_scale
        rem_hi = raw_keep
        rem_lo = 0.0

        for bi in range(len(self._blocks_s)):
            b_sum = self._block_sum_w[bi]
            if b_sum < rem_hi + rem_lo:
                s1, e1 = _two_sum(rem_hi, -b_sum)
                rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
                continue

            # Target width ends inside block bi
            bs = self._blocks_s[bi]
            bw = self._blocks_w[bi]
            kept_segs = 0
            for idx in range(len(bs)):
                sw = bw[idx]
                rem = rem_hi + rem_lo
                if sw < rem:
                    s1, e1 = _two_sum(rem_hi, -sw)
                    rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
                    kept_segs = idx + 1
                else:
                    bw[idx] = max(0.0, rem)
                    kept_segs = idx + 1
                    break

            del bs[kept_segs:]
            del bw[kept_segs:]
            self._block_max_s[bi] = bs[-1]
            self._block_sum_w[bi] = math.fsum(bw)
            del self._blocks_s[bi + 1 :]
            del self._blocks_w[bi + 1 :]
            del self._block_max_s[bi + 1 :]
            del self._block_sum_w[bi + 1 :]
            return

    def _trim_right(self, trim_width: float) -> None:
        """Trim ``trim_width`` walking from the RIGHT (called only when <= 50% of width)."""
        raw_rem = trim_width / self._width_scale
        rem_hi = raw_rem
        rem_lo = 0.0

        while self._blocks_s and self._block_sum_w[-1] <= rem_hi + rem_lo:
            b_sum = self._block_sum_w[-1]
            s1, e1 = _two_sum(rem_hi, -b_sum)
            rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
            self._blocks_s.pop()
            self._blocks_w.pop()
            self._block_max_s.pop()
            self._block_sum_w.pop()

        if not self._blocks_s:
            return

        bs = self._blocks_s[-1]
        bw = self._blocks_w[-1]
        while bs:
            rem = rem_hi + rem_lo
            if rem <= 0.0:
                break
            sw = bw[-1]
            if sw <= rem:
                s1, e1 = _two_sum(rem_hi, -sw)
                rem_hi, rem_lo = _two_sum(s1, rem_lo + e1)
                bs.pop()
                bw.pop()
            else:
                bw[-1] = sw - rem
                break

        if not bs:
            self._blocks_s.pop()
            self._blocks_w.pop()
            self._block_max_s.pop()
            self._block_sum_w.pop()
        else:
            self._block_max_s[-1] = bs[-1]
            self._block_sum_w[-1] = math.fsum(bw)

    def clip_domain(self, y_raw_lo: float, y_lo: float, target_width: float) -> None:
        """Clip domain from ``[y_raw_lo, ...]`` to ``[y_lo, y_lo + target_width]``.

        Avoids catastrophic cancellation at tiny ``alpha`` by keeping ``target_width``
        walking from the LEFT whenever ``target_width < 0.5 * remaining_width``.
        """
        if target_width <= 0.0:
            self._clear()
            return

        self._trim_left_compensated(y_lo, y_raw_lo)
        rem_width = self.total_width()
        if rem_width <= 0.0:
            return

        if target_width < 0.5 * rem_width:
            self._keep_left(target_width)
        else:
            right_trim = rem_width - target_width
            if right_trim > 0.0:
                self._trim_right(right_trim)

    def scale_state(self, alpha: float) -> None:
        """Transform ``W(y)`` into ``V(e) = W(alpha * e)`` without overflow."""
        if alpha == 1.0 or not self._blocks_s:
            return
        if alpha < _SCALE_RENORM_MIN:
            self._materialize(extra_slope_mult=alpha, extra_width_div=alpha)
            return

        next_s = self._slope_scale * alpha
        next_w = self._width_scale / alpha
        if next_s < _SCALE_RENORM_MIN or next_w > _SCALE_RENORM_MAX:
            self._materialize(extra_slope_mult=alpha, extra_width_div=alpha)
        else:
            self._slope_scale = next_s
            self._width_scale = next_w


# ---------------------------------------------------------------------------
# Contractive forward-intersected reachability & DP policy solver
# ---------------------------------------------------------------------------
def _compute_reachability_envelope(
    *,
    horizon: int,
    e_min: float,
    e_max: float,
    e_init: float,
    e_term_min: float,
    e_term_max: float,
    alpha: float,
    delta_minus: Sequence[float],
    delta_plus: Sequence[float],
) -> tuple[list[float], list[float]]:
    """Compute contractive forward-intersected reachability envelope ``[feas_min, feas_max]``."""
    scale = max(1.0, e_max, abs(e_init))
    tol = _FEAS_TOL_SCALE * scale

    # 1. Contractive forward pass (pure multiplication by alpha; zero division)
    fwd_min = [0.0] * (horizon + 1)
    fwd_max = [0.0] * (horizon + 1)
    fwd_min[0] = e_init
    fwd_max[0] = e_init

    for t in range(horizon):
        bound_lo = e_term_min if t == horizon - 1 else e_min
        bound_hi = e_term_max if t == horizon - 1 else e_max
        lo = max(bound_lo, alpha * fwd_min[t] - delta_minus[t])
        hi = min(bound_hi, alpha * fwd_max[t] + delta_plus[t])
        if lo > hi + tol:
            raise ValueError(
                f"Infeasible storage bounds at step {t + 1}: "
                f"minimum reachable SoC {lo:.6g} exceeds maximum {hi:.6g}"
            )
        if lo > hi:
            mid = 0.5 * (lo + hi)
            lo = mid
            hi = mid
        fwd_min[t + 1] = lo
        fwd_max[t + 1] = hi

    # 2. Backward intersection in alpha-scaled units (0.0 slack, no /alpha blowup)
    feas_min = list(fwd_min)
    feas_max = list(fwd_max)

    if alpha < _MIN_COUPLED_ALPHA:
        # Decoupled regime: step t+1 does not constrain step t beyond fwd bounds
        return feas_min, feas_max

    for t in range(horizon - 1, -1, -1):
        y_lo = feas_min[t + 1] - delta_plus[t]
        y_hi = feas_max[t + 1] + delta_minus[t]
        f_lo = fwd_min[t]
        f_hi = fwd_max[t]
        af_lo = alpha * f_lo
        af_hi = alpha * f_hi

        if y_lo > af_hi + tol or y_hi < af_lo - tol:
            raise ValueError(
                f"Infeasible storage terminal reachability at step {t}: "
                f"required alpha*e in [{y_lo:.6g}, {y_hi:.6g}], "
                f"available [{af_lo:.6g}, {af_hi:.6g}]"
            )

        if t == 0:
            feas_min[0] = e_init
            feas_max[0] = e_init
            continue

        if y_lo <= af_lo:
            r_lo = f_lo
        elif y_lo >= af_hi:
            r_lo = f_hi
        else:
            r_lo = min(f_hi, max(f_lo, y_lo / alpha))
            if alpha * r_lo < y_lo and r_lo < f_hi:
                nxt = math.nextafter(r_lo, math.inf)
                if nxt <= f_hi and alpha * nxt <= y_hi:
                    r_lo = nxt

        if y_hi >= af_hi:
            r_hi = f_hi
        elif y_hi <= af_lo:
            r_hi = f_lo
        else:
            r_hi = max(f_lo, min(f_hi, y_hi / alpha))
            if alpha * r_hi > y_hi and r_hi > f_lo:
                prv = math.nextafter(r_hi, -math.inf)
                if prv >= f_lo and alpha * prv >= y_lo:
                    r_hi = prv

        if r_lo > r_hi + tol:
            raise ValueError(
                f"Infeasible backward-intersected SoC at step {t}: [{r_lo:.6g}, {r_hi:.6g}]"
            )
        if r_lo > r_hi:
            mid = 0.5 * (r_lo + r_hi)
            r_lo = mid
            r_hi = mid

        feas_min[t] = r_lo
        feas_max[t] = r_hi

    return feas_min, feas_max


def _median_sorted_merge(
    thresholds_desc: Sequence[float], shifted_bps_asc: Sequence[float]
) -> float:
    """Return exact median of ``k`` descending thresholds and ``k + 1`` ascending values."""
    k = len(thresholds_desc)
    if k == 0:
        return shifted_bps_asc[0]
    combined = [*thresholds_desc, *shifted_bps_asc]
    combined.sort()
    return combined[k]


def _rollout_baseline(
    *,
    steps: Sequence[_StepCostPWL],
    e_init: float,
    alpha: float,
    feas_min: Sequence[float],
    feas_max: Sequence[float],
    delta_minus: Sequence[float],
    delta_plus: Sequence[float],
) -> tuple[list[float], list[float], list[float], float]:
    """Roll out feasible no-shifting baseline under identical reachability envelope."""
    horizon = len(steps)
    soc = [0.0] * (horizon + 1)
    charge = [0.0] * horizon
    discharge = [0.0] * horizon
    step_costs = [0.0] * horizon

    soc[0] = e_init
    for t in range(horizon):
        y = alpha * soc[t]
        lo = max(feas_min[t + 1], y - delta_minus[t])
        hi = min(feas_max[t + 1], y + delta_plus[t])
        e_next = 0.5 * (lo + hi) if lo > hi else min(hi, max(lo, y))
        de = e_next - y
        step = steps[t]
        if de >= 0.0:
            c_val = min(step.c_max_mwh, max(0.0, de / step.eta_c))
            d_val = 0.0
        else:
            c_val = 0.0
            d_val = min(step.d_max_mwh, max(0.0, -de * step.eta_d))
        e_actual = min(
            feas_max[t + 1],
            max(feas_min[t + 1], y + step.eta_c * c_val - d_val / step.eta_d),
        )
        soc[t + 1] = e_actual
        charge[t] = c_val
        discharge[t] = d_val
        step_costs[t] = _step_raw_cost(
            c_val,
            d_val,
            step.net_load_mwh,
            step.import_price_eur_mwh,
            step.export_price_eur_mwh,
            step.charge_cost_eur_mwh,
            step.discharge_cost_eur_mwh,
        )

    return soc, charge, discharge, math.fsum(step_costs)


def solve_optimal_temporal_shift(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact optimal BESS/P2X temporal shifting via Backward Slope Trick DP.

    Args:
        params: Dictionary specifying horizon energy profiles, prices, and storage
            bounds:
            - ``net_load_mwh``: Sequence[float] (MWh per step, ``load - renewable``;
              positive is deficit, negative is renewable surplus).
            - ``import_price_eur_mwh``: Sequence[float] | float (€/MWh total marginal
              cost of residual-mix grid import = wholesale + carbon + GoO penalty).
            - ``export_price_eur_mwh``: Optional Sequence[float] | float (€/MWh
              surplus export revenue; defaults to ``import_price_eur_mwh``). Must
              satisfy ``export_price_eur_mwh[t] <= import_price_eur_mwh[t]``.
            - ``energy_capacity_mwh``: float >= 0 (upper SoC bound, MWh).
            - ``min_soc_mwh``: float >= 0 (lower SoC bound, MWh, default 0.0).
            - ``initial_soc_mwh``: float in ``[min_soc_mwh, energy_capacity_mwh]``.
            - ``max_charge_mwh``: Sequence[float] | float >= 0 (max charge energy
              per step, MWh).
            - ``max_discharge_mwh``: Sequence[float] | float >= 0 (max discharge
              energy per step, MWh).
            - ``charge_efficiency``: float in ``(0, 1]`` (default 0.95).
            - ``discharge_efficiency``: float in ``(0, 1]`` (default 0.95).
            - ``retention_per_step``: float in ``[0, 1]`` (``alpha``, default 1.0).
            - ``charge_cost_eur_mwh``: float >= 0 (default 0.0).
            - ``discharge_cost_eur_mwh``: float >= 0 (default 0.0).
            - ``terminal_mode``: ``"free" | "cyclic" | "fixed" | "bounds"``
              (default ``"free"``).
            - ``terminal_soc_mwh``: Optional float (required if ``"fixed"``).
            - ``terminal_min_soc_mwh``: Optional float (for ``"bounds"``).
            - ``terminal_max_soc_mwh``: Optional float (for ``"bounds"``).

    Returns:
        Dictionary containing optimal and baseline trajectories (``soc_mwh``,
        ``charge_mwh``, ``discharge_mwh``, ``grid_import_mwh``, ``surplus_export_mwh``),
        exact objective costs (``optimized_cost_eur``, ``baseline_cost_eur``,
        ``cost_savings_eur``), and reachability envelope metadata.
    """
    raw_net_load = params.get("net_load_mwh")
    if (
        not isinstance(raw_net_load, Sequence)
        or isinstance(raw_net_load, (str, bytes, bytearray))
        or len(raw_net_load) == 0
    ):
        raise ValueError("net_load_mwh must be a non-empty sequence of finite floats")
    horizon = len(raw_net_load)
    net_load = _as_float_series(raw_net_load, horizon, "net_load_mwh")

    import_prices = _as_float_series(
        params.get("import_price_eur_mwh", 0.0), horizon, "import_price_eur_mwh"
    )
    raw_export = params.get("export_price_eur_mwh")
    export_prices = (
        list(import_prices)
        if raw_export is None
        else _as_float_series(raw_export, horizon, "export_price_eur_mwh")
    )
    for t in range(horizon):
        if export_prices[t] > import_prices[t] + 1e-12 * max(
            1.0, abs(import_prices[t])
        ):
            raise ValueError(
                f"Non-convex pricing at step {t}: export_price_eur_mwh "
                f"({export_prices[t]}) exceeds import_price_eur_mwh ({import_prices[t]})"
            )
        if export_prices[t] > import_prices[t]:
            export_prices[t] = import_prices[t]

    e_max = _as_nonneg_float(
        params.get("energy_capacity_mwh", 0.0), "energy_capacity_mwh"
    )
    e_min = _as_nonneg_float(params.get("min_soc_mwh", 0.0), "min_soc_mwh")
    if e_min > e_max:
        raise ValueError(
            f"min_soc_mwh ({e_min}) cannot exceed energy_capacity_mwh ({e_max})"
        )
    e_init = _as_finite_float(params.get("initial_soc_mwh", e_min), "initial_soc_mwh")
    if e_init < e_min or e_init > e_max:
        raise ValueError(
            f"initial_soc_mwh ({e_init}) must lie within [{e_min}, {e_max}]"
        )

    c_max_series = _as_float_series(
        params.get("max_charge_mwh", 0.0), horizon, "max_charge_mwh", non_negative=True
    )
    d_max_series = _as_float_series(
        params.get("max_discharge_mwh", 0.0),
        horizon,
        "max_discharge_mwh",
        non_negative=True,
    )

    eta_c = _as_finite_float(
        params.get("charge_efficiency", _DEFAULT_CHARGE_EFFICIENCY), "charge_efficiency"
    )
    eta_d = _as_finite_float(
        params.get("discharge_efficiency", _DEFAULT_DISCHARGE_EFFICIENCY),
        "discharge_efficiency",
    )
    if not (0.0 < eta_c <= 1.0):
        raise ValueError(f"charge_efficiency must be in (0, 1], got {eta_c}")
    if not (0.0 < eta_d <= 1.0):
        raise ValueError(f"discharge_efficiency must be in (0, 1], got {eta_d}")

    alpha = _as_finite_float(
        params.get("retention_per_step", _DEFAULT_RETENTION_PER_STEP),
        "retention_per_step",
    )
    if not (0.0 <= alpha <= 1.0):
        raise ValueError(f"retention_per_step must be in [0, 1], got {alpha}")

    charge_cost = _as_nonneg_float(
        params.get("charge_cost_eur_mwh", _DEFAULT_THROUGHPUT_COST_EUR_MWH),
        "charge_cost_eur_mwh",
    )
    discharge_cost = _as_nonneg_float(
        params.get("discharge_cost_eur_mwh", _DEFAULT_THROUGHPUT_COST_EUR_MWH),
        "discharge_cost_eur_mwh",
    )

    terminal_mode = str(params.get("terminal_mode", "free"))
    if terminal_mode == "free":
        e_term_min, e_term_max = e_min, e_max
    elif terminal_mode == "cyclic":
        e_term_min, e_term_max = e_init, e_init
    elif terminal_mode == "fixed":
        raw_target = params.get("terminal_soc_mwh")
        if raw_target is None:
            raise ValueError("terminal_soc_mwh is required when terminal_mode='fixed'")
        target = _as_finite_float(raw_target, "terminal_soc_mwh")
        if target < e_min or target > e_max:
            raise ValueError(
                f"terminal_soc_mwh ({target}) must lie in [{e_min}, {e_max}]"
            )
        e_term_min, e_term_max = target, target
    elif terminal_mode == "bounds":
        raw_tmin = params.get("terminal_min_soc_mwh", e_min)
        raw_tmax = params.get("terminal_max_soc_mwh", e_max)
        e_term_min = _as_finite_float(raw_tmin, "terminal_min_soc_mwh")
        e_term_max = _as_finite_float(raw_tmax, "terminal_max_soc_mwh")
        if e_term_min < e_min or e_term_max > e_max or e_term_min > e_term_max:
            raise ValueError(
                f"terminal bounds [{e_term_min}, {e_term_max}] must satisfy "
                f"{e_min} <= min <= max <= {e_max}"
            )
    else:
        raise ValueError(
            f"Unsupported terminal_mode {terminal_mode!r}; "
            "expected 'free', 'cyclic', 'fixed', or 'bounds'"
        )

    inv_eta_d = 1.0 / eta_d
    delta_plus = [eta_c * c_max_series[t] for t in range(horizon)]
    delta_minus = [d_max_series[t] * inv_eta_d for t in range(horizon)]

    feas_min, feas_max = _compute_reachability_envelope(
        horizon=horizon,
        e_min=e_min,
        e_max=e_max,
        e_init=e_init,
        e_term_min=e_term_min,
        e_term_max=e_term_max,
        alpha=alpha,
        delta_minus=delta_minus,
        delta_plus=delta_plus,
    )

    steps = [
        _build_step_cost_pwl(
            net_load_mwh=net_load[t],
            import_price_eur_mwh=import_prices[t],
            export_price_eur_mwh=export_prices[t],
            charge_cost_eur_mwh=charge_cost,
            discharge_cost_eur_mwh=discharge_cost,
            c_max_mwh=c_max_series[t],
            d_max_mwh=d_max_series[t],
            eta_c=eta_c,
            eta_d=eta_d,
        )
        for t in range(horizon)
    ]

    base_soc, base_c, base_d, base_cost = _rollout_baseline(
        steps=steps,
        e_init=e_init,
        alpha=alpha,
        feas_min=feas_min,
        feas_max=feas_max,
        delta_minus=delta_minus,
        delta_plus=delta_plus,
    )

    opt_soc = [0.0] * (horizon + 1)
    opt_c = [0.0] * horizon
    opt_d = [0.0] * horizon
    opt_step_costs = [0.0] * horizon
    opt_soc[0] = e_init

    if alpha < _MIN_COUPLED_ALPHA:
        # Decoupled regime (alpha == 0.0 or subnormal alpha < 1e-300): exact 1D solve per step
        for t in range(horizon):
            y = alpha * opt_soc[t]
            lo = max(feas_min[t + 1], y - delta_minus[t])
            hi = min(feas_max[t + 1], y + delta_plus[t])
            if lo > hi:
                e_next = 0.5 * (lo + hi)
            else:
                opt_de = _minimize_step_pwl(steps[t], lo - y, hi - y)
                e_next = min(hi, max(lo, y + opt_de))
            de = e_next - y
            c_val, d_val, c_cost = _recover_step_primal(steps[t], de)
            e_actual = min(
                feas_max[t + 1],
                max(feas_min[t + 1], y + eta_c * c_val - d_val * inv_eta_d),
            )
            opt_soc[t + 1] = e_actual
            opt_c[t] = c_val
            opt_d[t] = d_val
            opt_step_costs[t] = c_cost
    else:
        # Backward Slope Trick DP over forward-intersected reachability envelope
        pwl = _ConvexPWL(feas_max[horizon] - feas_min[horizon])
        policy_thresholds: list[tuple[float, ...]] = [() for _ in range(horizon)]

        for t in range(horizon - 1, -1, -1):
            step = steps[t]
            r_min_next = feas_min[t + 1]
            r_max_next = feas_max[t + 1]

            # 1. Extract O(k) optimal policy thresholds x_j for V_{t+1}'(x) = -m_j
            if step.slopes:
                thresh_list: list[float] = []
                for m_j in step.slopes:
                    x_j = r_min_next + pwl.query_prefix_width(-m_j)
                    thresh_list.append(min(r_max_next, max(r_min_next, x_j)))
                policy_thresholds[t] = tuple(thresh_list)

            if t == 0:
                break

            # 2. Infimal convolution W_raw = V_{t+1} (x) h_tilde_t
            bps = step.breakpoints
            for j, m_j in enumerate(step.slopes):
                seg_w = bps[j + 1] - bps[j]
                if seg_w > 0.0:
                    pwl.insert_segment(-m_j, seg_w)

            # 3. Domain clip to [alpha * feas_min[t], alpha * feas_max[t]]
            y_raw_lo = r_min_next - delta_plus[t]
            y_lo = alpha * feas_min[t]
            target_w = alpha * (feas_max[t] - feas_min[t])
            pwl.clip_domain(y_raw_lo, y_lo, target_w)

            # 4. Contractive state scaling V_t(e) = W_t(alpha * e)
            pwl.scale_state(alpha)

            # 5. Tiny alpha: alpha * (alpha * dE) underflows after a zero-power
            # step and the clip wipes the representation although the envelope
            # still has positive width. There V_t has slope O(alpha^k), i.e. 0
            # against any step slope, so restore it as flat over the envelope.
            span_t = feas_max[t] - feas_min[t]
            if span_t > 0.0 and pwl.total_width() <= 0.0:
                pwl = _ConvexPWL(span_t)

        # Contractive forward primal rollout
        for t in range(horizon):
            step = steps[t]
            y = alpha * opt_soc[t]
            lo = max(feas_min[t + 1], y - delta_minus[t])
            hi = min(feas_max[t + 1], y + delta_plus[t])
            if lo >= hi:
                e_next = 0.5 * (lo + hi)
            else:
                shifted_bps = [y + bp for bp in step.breakpoints]
                e_cand = _median_sorted_merge(policy_thresholds[t], shifted_bps)
                e_next = min(hi, max(lo, e_cand))
            de = e_next - y
            c_val, d_val, c_cost = _recover_step_primal(step, de)
            e_actual = min(
                feas_max[t + 1],
                max(feas_min[t + 1], y + eta_c * c_val - d_val * inv_eta_d),
            )
            opt_soc[t + 1] = e_actual
            opt_c[t] = c_val
            opt_d[t] = d_val
            opt_step_costs[t] = c_cost

    opt_cost = math.fsum(opt_step_costs)

    # Guard against 1-ULP floating-point tie inversions on degenerate flat objectives
    if opt_cost > base_cost:
        opt_soc = list(base_soc)
        opt_c = list(base_c)
        opt_d = list(base_d)
        opt_cost = base_cost

    opt_import = [max(0.0, net_load[t] + opt_c[t] - opt_d[t]) for t in range(horizon)]
    opt_export = [
        max(0.0, -(net_load[t] + opt_c[t] - opt_d[t])) for t in range(horizon)
    ]
    base_import = [
        max(0.0, net_load[t] + base_c[t] - base_d[t]) for t in range(horizon)
    ]
    base_export = [
        max(0.0, -(net_load[t] + base_c[t] - base_d[t])) for t in range(horizon)
    ]

    return {
        "optimized_cost_eur": opt_cost,
        "baseline_cost_eur": base_cost,
        "cost_savings_eur": max(0.0, base_cost - opt_cost),
        "soc_mwh": opt_soc,
        "charge_mwh": opt_c,
        "discharge_mwh": opt_d,
        "grid_import_mwh": opt_import,
        "surplus_export_mwh": opt_export,
        "baseline_soc_mwh": base_soc,
        "baseline_charge_mwh": base_c,
        "baseline_discharge_mwh": base_d,
        "baseline_grid_import_mwh": base_import,
        "baseline_surplus_export_mwh": base_export,
        "feas_min_mwh": feas_min,
        "feas_max_mwh": feas_max,
        "decoupled": alpha < _MIN_COUPLED_ALPHA,
    }


# ---------------------------------------------------------------------------
# Multi-site corporate 24/7 GoO / RFNBO portfolio engine
# ---------------------------------------------------------------------------
def _resolve_residual_mix_by_zone(
    raw_ef: Any,
    zones: Sequence[str],
    horizon: int,
) -> dict[str, list[float]]:
    """Resolve hourly residual-mix emission factors (gCO2e/kWh) per bidding zone."""
    if raw_ef is None:
        return {z: [_DEFAULT_RESIDUAL_MIX_GCO2_KWH] * horizon for z in zones}
    if isinstance(raw_ef, Mapping):
        out: dict[str, list[float]] = {}
        default_series = (
            _as_float_series(
                raw_ef["default"],
                horizon,
                "residual_mix_gco2_kwh.default",
                non_negative=True,
            )
            if "default" in raw_ef
            else [_DEFAULT_RESIDUAL_MIX_GCO2_KWH] * horizon
        )
        for z in zones:
            if z in raw_ef:
                out[z] = _as_float_series(
                    raw_ef[z],
                    horizon,
                    f"residual_mix_gco2_kwh[{z!r}]",
                    non_negative=True,
                )
            else:
                out[z] = list(default_series)
        return out
    shared = _as_float_series(
        raw_ef, horizon, "residual_mix_gco2_kwh", non_negative=True
    )
    return {z: list(shared) for z in zones}


def _resolve_zone_correlation(
    asset_zone: str,
    load_zones: set[str],
    interconnected: Mapping[str, Sequence[str]],
    direct_connection: bool,
    require_zone_match: bool,
    primary_load_zone: str,
) -> str | None:
    """Return the matched corporate load zone for an asset, or ``None`` if mismatched."""
    if not require_zone_match:
        return primary_load_zone
    if asset_zone in load_zones:
        return asset_zone
    if direct_connection:
        return primary_load_zone
    allowed = interconnected.get(asset_zone, ())
    for candidate in allowed:
        if candidate in load_zones:
            return candidate
    return None


def _compute_cost_breakdown(
    *,
    grid_import_mwh: Sequence[float],
    surplus_export_mwh: Sequence[float],
    charge_mwh: Sequence[float],
    discharge_mwh: Sequence[float],
    wholesale_prices: Sequence[float],
    export_prices: Sequence[float],
    carbon_cost_per_mwh: Sequence[float],
    goo_penalty_eur_mwh: float,
    charge_cost_eur_mwh: float,
    discharge_cost_eur_mwh: float,
) -> dict[str, float]:
    """Compute itemized EUR costs using ``math.fsum``."""
    horizon = len(grid_import_mwh)
    wholesale_import = math.fsum(
        wholesale_prices[t] * grid_import_mwh[t] for t in range(horizon)
    )
    export_revenue = math.fsum(
        export_prices[t] * surplus_export_mwh[t] for t in range(horizon)
    )
    net_wholesale = wholesale_import - export_revenue
    carbon_cost = math.fsum(
        carbon_cost_per_mwh[t] * grid_import_mwh[t] for t in range(horizon)
    )
    goo_cost = math.fsum(
        goo_penalty_eur_mwh * grid_import_mwh[t] for t in range(horizon)
    )
    degradation = math.fsum(
        charge_cost_eur_mwh * charge_mwh[t] + discharge_cost_eur_mwh * discharge_mwh[t]
        for t in range(horizon)
    )
    total = math.fsum([net_wholesale, carbon_cost, goo_cost, degradation])
    return {
        "wholesale_import_cost_eur": wholesale_import,
        "surplus_export_revenue_eur": export_revenue,
        "net_wholesale_cost_eur": net_wholesale,
        "carbon_cost_eur": carbon_cost,
        "goo_shortfall_cost_eur": goo_cost,
        "degradation_cost_eur": degradation,
        "total_cost_eur": total,
    }


def evaluate_corporate_goo_portfolio(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate a multi-site corporate 24/7 CFE / RFNBO GoO portfolio with optimal storage.

    Args:
        payload: Plain dictionary containing:
            - ``dt_hours``: Step duration in hours (default ``1.0``, must be > 0).
            - ``month_indices``: Optional length-``T`` int sequence of month labels.
            - ``load_sites``: Non-empty sequence of site dicts, each with
              ``site_id`` (str), ``bidding_zone`` (str), and ``load_mw`` (MW).
            - ``renewable_assets``: Optional sequence of asset dicts, each with
              ``asset_id`` (str), ``bidding_zone`` (str), ``generation_mw`` (MW),
              and optional ``technology`` (str), ``additional`` (bool, default True),
              ``direct_connection`` (bool, default False), and
              ``ppa_price_eur_mwh`` (float >= 0, default 0.0).
            - ``market``: Optional dict with ``wholesale_price_eur_mwh`` (€/MWh),
              ``export_price_eur_mwh`` (€/MWh), ``residual_mix_gco2_kwh``
              (gCO2e/kWh, scalar/sequence or per-zone dict),
              ``carbon_price_eur_tco2`` (€/tCO2e, default 0.0), and
              ``goo_shortfall_penalty_eur_mwh`` (€/MWh, default 0.0).
            - ``storage``: Optional dict defining co-located or virtual BESS / P2X
              buffer parameters (capacity MWh, power MW, efficiencies, retention
              ``alpha in [0, 1]``, throughput cost €/MWh, terminal mode/bounds,
              ``renewable_only_charging`` bool, ``annualized_capex_eur`` €).
            - ``compliance``: Optional dict with ``target_cfe_score`` (default 0.90),
              ``require_bidding_zone_match`` (default True), ``require_additionality``
              (default True), ``interconnected_zones`` (dict), ``rfnbo_temporal_mode``
              (``"hourly"`` or ``"monthly"``), and ``rfnbo_target_score``.
            - ``include_timeseries``: Optional bool (default True).

    Returns:
        Dictionary with portfolio summary, accounting scores (24/7 hourly CFE,
        monthly RFNBO, annual volumetric, greenwashing gaps), per-site and
        per-asset breakdowns, monthly breakdown, baseline vs optimized storage
        dispatch & cost breakdown, RFNBO compliance verdict, and MAC.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping")

    dt_hours = _as_finite_float(payload.get("dt_hours", _DEFAULT_DT_HOURS), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError(f"dt_hours must be > 0, got {dt_hours}")

    include_timeseries = _as_bool(
        payload.get("include_timeseries", True), "include_timeseries"
    )

    # --- 1. Validate & aggregate corporate load sites ---
    raw_sites = payload.get("load_sites")
    if (
        not isinstance(raw_sites, Sequence)
        or isinstance(raw_sites, (str, bytes, bytearray))
        or len(raw_sites) == 0
    ):
        raise ValueError("load_sites must be a non-empty sequence of site dicts")

    first_site = raw_sites[0]
    if not isinstance(first_site, Mapping) or "load_mw" not in first_site:
        raise ValueError("Each load site must be a mapping containing 'load_mw'")
    first_load = first_site["load_mw"]
    if (
        not isinstance(first_load, Sequence)
        or isinstance(first_load, (str, bytes, bytearray))
        or len(first_load) == 0
    ):
        raise ValueError("load_sites[0].load_mw must be a non-empty sequence")
    horizon = len(first_load)
    month_indices = _validate_month_indices(
        payload.get("month_indices"), horizon, dt_hours
    )

    # Compliance settings
    raw_compliance = payload.get("compliance")
    compliance_cfg: Mapping[str, Any] = (
        raw_compliance if isinstance(raw_compliance, Mapping) else {}
    )
    if raw_compliance is not None and not isinstance(raw_compliance, Mapping):
        raise ValueError("compliance must be a mapping when provided")

    target_cfe = _as_finite_float(
        compliance_cfg.get("target_cfe_score", _DEFAULT_TARGET_CFE_SCORE),
        "compliance.target_cfe_score",
    )
    if not (0.0 <= target_cfe <= 1.0):
        raise ValueError(
            f"compliance.target_cfe_score must be in [0, 1], got {target_cfe}"
        )

    require_zone_match = _as_bool(
        compliance_cfg.get("require_bidding_zone_match", True),
        "compliance.require_bidding_zone_match",
    )
    require_additionality = _as_bool(
        compliance_cfg.get("require_additionality", True),
        "compliance.require_additionality",
    )
    rfnbo_temporal_mode = str(compliance_cfg.get("rfnbo_temporal_mode", "hourly"))
    if rfnbo_temporal_mode not in ("hourly", "monthly"):
        raise ValueError(
            f"compliance.rfnbo_temporal_mode must be 'hourly' or 'monthly', got {rfnbo_temporal_mode!r}"
        )
    raw_rfnbo_target = compliance_cfg.get("rfnbo_target_score")
    rfnbo_target = (
        target_cfe
        if raw_rfnbo_target is None
        else _as_finite_float(raw_rfnbo_target, "compliance.rfnbo_target_score")
    )
    if not (0.0 <= rfnbo_target <= 1.0):
        raise ValueError(
            f"compliance.rfnbo_target_score must be in [0, 1], got {rfnbo_target}"
        )

    raw_interconnected = compliance_cfg.get("interconnected_zones")
    interconnected_zones: dict[str, tuple[str, ...]] = {}
    if raw_interconnected is not None:
        if not isinstance(raw_interconnected, Mapping):
            raise ValueError("compliance.interconnected_zones must be a mapping")
        for src_zone, dst_zones in raw_interconnected.items():
            if not isinstance(dst_zones, Sequence) or isinstance(
                dst_zones, (str, bytes)
            ):
                raise ValueError(
                    f"compliance.interconnected_zones[{src_zone!r}] must be a sequence of zone names"
                )
            interconnected_zones[str(src_zone)] = tuple(str(z) for z in dst_zones)

    site_summaries: list[dict[str, Any]] = []
    load_by_zone: dict[str, list[float]] = {}
    load_zones_ordered: list[str] = []
    physical_load_by_zone: dict[str, list[float]] = {}
    physical_zones_ordered: list[str] = []

    for idx, site in enumerate(raw_sites):
        if not isinstance(site, Mapping):
            raise ValueError(f"load_sites[{idx}] must be a mapping")
        site_id = str(site.get("site_id", f"site-{idx}"))
        zone = str(site.get("bidding_zone", "DEFAULT"))
        eff_zone = zone if require_zone_match else "PORTFOLIO"
        load_mw = _as_float_series(
            site.get("load_mw"),
            horizon,
            f"load_sites[{idx}].load_mw",
            non_negative=True,
        )
        load_mwh = [p * dt_hours for p in load_mw]
        site_total_mwh = math.fsum(load_mwh)

        if zone not in physical_load_by_zone:
            physical_load_by_zone[zone] = [0.0] * horizon
            physical_zones_ordered.append(zone)
        phys_acc = physical_load_by_zone[zone]
        for t in range(horizon):
            phys_acc[t] += load_mwh[t]

        if eff_zone not in load_by_zone:
            load_by_zone[eff_zone] = [0.0] * horizon
            load_zones_ordered.append(eff_zone)
        zone_acc = load_by_zone[eff_zone]
        for t in range(horizon):
            zone_acc[t] += load_mwh[t]

        site_summaries.append(
            {
                "site_id": site_id,
                "bidding_zone": zone,
                "total_load_mwh": site_total_mwh,
                "peak_load_mw": max(load_mw),
            }
        )

    zone_load_totals = {z: math.fsum(load_by_zone[z]) for z in load_zones_ordered}
    primary_zone = sorted(load_zones_ordered, key=lambda z: (-zone_load_totals[z], z))[
        0
    ]
    load_zone_set = set(load_zones_ordered)
    physical_zone_totals = {
        z: math.fsum(physical_load_by_zone[z]) for z in physical_zones_ordered
    }
    primary_physical_zone = sorted(
        physical_zones_ordered, key=lambda z: (-physical_zone_totals[z], z)
    )[0]
    physical_zone_set = set(physical_zones_ordered)

    # --- 2. Validate & filter contracted renewable assets ---
    raw_assets = payload.get("renewable_assets", ())
    if not isinstance(raw_assets, Sequence) or isinstance(
        raw_assets, (str, bytes, bytearray)
    ):
        raise ValueError("renewable_assets must be a sequence of asset dicts")

    eligible_re_by_zone: dict[str, list[float]] = {
        z: [0.0] * horizon for z in load_zones_ordered
    }
    asset_summaries: list[dict[str, Any]] = []
    total_re_gen_parts: list[float] = []
    non_additional_gen_parts: list[float] = []
    physical_zone_unmatched_parts: list[float] = []
    additionality_ineligible_parts: list[float] = []
    zone_mismatch_parts: list[float] = []
    ppa_fixed_cost_parts: list[float] = []

    for idx, asset in enumerate(raw_assets):
        if not isinstance(asset, Mapping):
            raise ValueError(f"renewable_assets[{idx}] must be a mapping")
        asset_id = str(asset.get("asset_id", f"asset-{idx}"))
        technology = str(asset.get("technology", "renewable"))
        asset_zone = str(asset.get("bidding_zone", primary_physical_zone))
        additional = _as_bool(
            asset.get("additional", True), f"renewable_assets[{idx}].additional"
        )
        direct_conn = _as_bool(
            asset.get("direct_connection", False),
            f"renewable_assets[{idx}].direct_connection",
        )
        ppa_price = _as_nonneg_float(
            asset.get("ppa_price_eur_mwh", 0.0),
            f"renewable_assets[{idx}].ppa_price_eur_mwh",
        )
        gen_mw = _as_float_series(
            asset.get("generation_mw"),
            horizon,
            f"renewable_assets[{idx}].generation_mw",
            non_negative=True,
        )
        gen_mwh = [p * dt_hours for p in gen_mw]
        asset_total_mwh = math.fsum(gen_mwh)
        total_re_gen_parts.append(asset_total_mwh)
        ppa_fixed_cost_parts.append(asset_total_mwh * ppa_price)

        if not additional:
            non_additional_gen_parts.append(asset_total_mwh)

        physical_matched_zone = _resolve_zone_correlation(
            asset_zone=asset_zone,
            load_zones=physical_zone_set,
            interconnected=interconnected_zones,
            direct_connection=direct_conn,
            require_zone_match=True,
            primary_load_zone=primary_physical_zone,
        )
        if physical_matched_zone is None:
            physical_zone_unmatched_parts.append(asset_total_mwh)

        passes_add = (not require_additionality) or additional
        matched_zone = _resolve_zone_correlation(
            asset_zone=asset_zone,
            load_zones=load_zone_set,
            interconnected=interconnected_zones,
            direct_connection=direct_conn,
            require_zone_match=require_zone_match,
            primary_load_zone=primary_zone,
        )
        passes_geo = matched_zone is not None

        if passes_add and passes_geo and matched_zone is not None:
            eligible = True
            reason: str | None = None
            re_acc = eligible_re_by_zone[matched_zone]
            for t in range(horizon):
                re_acc[t] += gen_mwh[t]
        else:
            eligible = False
            if not passes_add and not passes_geo:
                reason = "non_additional_and_zone_mismatch"
                additionality_ineligible_parts.append(asset_total_mwh)
            elif not passes_add:
                reason = "non_additional"
                additionality_ineligible_parts.append(asset_total_mwh)
            else:
                reason = "zone_mismatch"
                zone_mismatch_parts.append(asset_total_mwh)

        asset_summaries.append(
            {
                "asset_id": asset_id,
                "technology": technology,
                "bidding_zone": asset_zone,
                "matched_load_zone": matched_zone if eligible else None,
                "additional": additional,
                "direct_connection": direct_conn,
                "eligible": eligible,
                "ineligibility_reason": reason,
                "total_generation_mwh": asset_total_mwh,
                "ppa_cost_eur": asset_total_mwh * ppa_price,
            }
        )

    total_load_mwh = math.fsum(zone_load_totals.values())
    total_renewable_generation_mwh = math.fsum(total_re_gen_parts)
    non_additional_generation_mwh = math.fsum(non_additional_gen_parts)
    physical_zone_unmatched_mwh = math.fsum(physical_zone_unmatched_parts)
    additionality_ineligible_mwh = math.fsum(additionality_ineligible_parts)
    zone_mismatch_mwh = math.fsum(zone_mismatch_parts)
    total_eligible_renewable_mwh = math.fsum(
        math.fsum(eligible_re_by_zone[z]) for z in load_zones_ordered
    )
    ppa_fixed_cost_eur = math.fsum(ppa_fixed_cost_parts)

    # Cross-zone stranded surplus (surplus in one zone coinciding with deficit in another)
    cross_zone_stranded_parts: list[float] = []
    if require_zone_match and len(load_zones_ordered) > 1:
        for t in range(horizon):
            zone_surplus_t = math.fsum(
                max(0.0, eligible_re_by_zone[z][t] - load_by_zone[z][t])
                for z in load_zones_ordered
            )
            zone_deficit_t = math.fsum(
                max(0.0, load_by_zone[z][t] - eligible_re_by_zone[z][t])
                for z in load_zones_ordered
            )
            cross_zone_stranded_parts.append(min(zone_surplus_t, zone_deficit_t))
    cross_zone_stranded_surplus_mwh = math.fsum(cross_zone_stranded_parts)

    # --- 3. Market prices & residual-mix emission factors ---
    raw_market = payload.get("market")
    market_cfg: Mapping[str, Any] = (
        raw_market if isinstance(raw_market, Mapping) else {}
    )
    if raw_market is not None and not isinstance(raw_market, Mapping):
        raise ValueError("market must be a mapping when provided")

    wholesale_prices = _as_float_series(
        market_cfg.get("wholesale_price_eur_mwh", 0.0),
        horizon,
        "market.wholesale_price_eur_mwh",
    )
    raw_exp_price = market_cfg.get("export_price_eur_mwh")
    export_prices = (
        list(wholesale_prices)
        if raw_exp_price is None
        else _as_float_series(raw_exp_price, horizon, "market.export_price_eur_mwh")
    )
    carbon_price = _as_nonneg_float(
        market_cfg.get("carbon_price_eur_tco2", _DEFAULT_CARBON_PRICE_EUR_TCO2),
        "market.carbon_price_eur_tco2",
    )
    goo_penalty = _as_nonneg_float(
        market_cfg.get(
            "goo_shortfall_penalty_eur_mwh", _DEFAULT_GOO_SHORTFALL_PENALTY_EUR_MWH
        ),
        "market.goo_shortfall_penalty_eur_mwh",
    )
    raw_residual_ef = market_cfg.get("residual_mix_gco2_kwh")
    if (
        not require_zone_match
        and isinstance(raw_residual_ef, Mapping)
        and "PORTFOLIO" not in raw_residual_ef
    ):
        phys_ef = _resolve_residual_mix_by_zone(
            raw_residual_ef, physical_zones_ordered, horizon
        )
        n_phys_zones = float(len(physical_zones_ordered))
        portfolio_ef: list[float] = []
        for t in range(horizon):
            total_l_t = math.fsum(
                physical_load_by_zone[z][t] for z in physical_zones_ordered
            )
            if total_l_t > 0.0:
                ef_t = (
                    math.fsum(
                        physical_load_by_zone[z][t] * phys_ef[z][t]
                        for z in physical_zones_ordered
                    )
                    / total_l_t
                )
            else:
                ef_t = (
                    math.fsum(phys_ef[z][t] for z in physical_zones_ordered)
                    / n_phys_zones
                )
            portfolio_ef.append(ef_t)
        residual_ef_by_zone = {"PORTFOLIO": portfolio_ef}
    else:
        residual_ef_by_zone = _resolve_residual_mix_by_zone(
            raw_residual_ef, load_zones_ordered, horizon
        )

    carbon_cost_per_mwh_by_zone: dict[str, list[float]] = {
        z: [carbon_price * (residual_ef_by_zone[z][t] / 1000.0) for t in range(horizon)]
        for z in load_zones_ordered
    }
    import_price_by_zone: dict[str, list[float]] = {
        z: [
            math.fsum(
                [wholesale_prices[t], carbon_cost_per_mwh_by_zone[z][t], goo_penalty]
            )
            for t in range(horizon)
        ]
        for z in load_zones_ordered
    }
    for z in load_zones_ordered:
        for t in range(horizon):
            if export_prices[t] > import_price_by_zone[z][t] + 1e-12 * max(
                1.0, abs(import_price_by_zone[z][t])
            ):
                raise ValueError(
                    f"Non-convex pricing in zone {z!r} at step {t}: "
                    f"export_price_eur_mwh ({export_prices[t]}) exceeds total "
                    f"import marginal cost ({import_price_by_zone[z][t]})"
                )

    # --- 4. Storage configuration & optimal temporal shifting dispatch ---
    raw_storage = payload.get("storage")
    if raw_storage is not None and not isinstance(raw_storage, Mapping):
        raise ValueError("storage must be a mapping or None")

    storage_capex_eur = 0.0
    storage_charge_cost = 0.0
    storage_discharge_cost = 0.0
    storage_zone: str | None = None
    renewable_only_charging = False

    opt_import_by_zone: dict[str, list[float]] = {}
    opt_export_by_zone: dict[str, list[float]] = {}
    base_import_by_zone: dict[str, list[float]] = {}
    base_export_by_zone: dict[str, list[float]] = {}

    opt_soc_series: list[float] = [0.0] * (horizon + 1)
    opt_charge_series: list[float] = [0.0] * horizon
    opt_discharge_series: list[float] = [0.0] * horizon
    base_soc_series: list[float] = [0.0] * (horizon + 1)
    base_charge_series: list[float] = [0.0] * horizon
    base_discharge_series: list[float] = [0.0] * horizon
    storage_decoupled = False

    if raw_storage is not None:
        raw_st_zone = raw_storage.get("bidding_zone")
        if raw_st_zone is None or not require_zone_match:
            storage_zone = primary_zone
        else:
            st_zone_str = str(raw_st_zone)
            if st_zone_str not in load_zone_set:
                raise ValueError(
                    f"storage.bidding_zone {st_zone_str!r} does not match any corporate load zone "
                    f"{sorted(load_zone_set)}"
                )
            storage_zone = st_zone_str

        e_cap = _as_nonneg_float(
            raw_storage.get("energy_capacity_mwh", raw_storage.get("e_max_mwh", 0.0)),
            "storage.energy_capacity_mwh",
        )
        e_min = _as_nonneg_float(
            raw_storage.get("min_soc_mwh", raw_storage.get("e_min_mwh", 0.0)),
            "storage.min_soc_mwh",
        )
        e_init = _as_finite_float(
            raw_storage.get("initial_soc_mwh", raw_storage.get("e_init_mwh", e_min)),
            "storage.initial_soc_mwh",
        )
        p_c_max = _as_nonneg_float(
            raw_storage.get("max_charge_mw", 0.0), "storage.max_charge_mw"
        )
        p_d_max = _as_nonneg_float(
            raw_storage.get("max_discharge_mw", 0.0), "storage.max_discharge_mw"
        )
        eta_c = _as_finite_float(
            raw_storage.get(
                "charge_efficiency",
                raw_storage.get("eta_c", _DEFAULT_CHARGE_EFFICIENCY),
            ),
            "storage.charge_efficiency",
        )
        eta_d = _as_finite_float(
            raw_storage.get(
                "discharge_efficiency",
                raw_storage.get("eta_d", _DEFAULT_DISCHARGE_EFFICIENCY),
            ),
            "storage.discharge_efficiency",
        )
        alpha = _as_finite_float(
            raw_storage.get(
                "retention_per_step",
                raw_storage.get("alpha", _DEFAULT_RETENTION_PER_STEP),
            ),
            "storage.retention_per_step",
        )
        throughput_cost = _as_nonneg_float(
            raw_storage.get(
                "throughput_cost_eur_mwh", _DEFAULT_THROUGHPUT_COST_EUR_MWH
            ),
            "storage.throughput_cost_eur_mwh",
        )
        storage_charge_cost = _as_nonneg_float(
            raw_storage.get("charge_cost_eur_mwh", throughput_cost),
            "storage.charge_cost_eur_mwh",
        )
        storage_discharge_cost = _as_nonneg_float(
            raw_storage.get("discharge_cost_eur_mwh", throughput_cost),
            "storage.discharge_cost_eur_mwh",
        )
        storage_capex_eur = _as_nonneg_float(
            raw_storage.get("annualized_capex_eur", 0.0),
            "storage.annualized_capex_eur",
        )
        renewable_only_charging = _as_bool(
            raw_storage.get("renewable_only_charging", False),
            "storage.renewable_only_charging",
        )

        st_load = load_by_zone[storage_zone]
        st_re = eligible_re_by_zone[storage_zone]
        st_net_load = [st_load[t] - st_re[t] for t in range(horizon)]

        c_cap_mwh = p_c_max * dt_hours
        d_cap_mwh = p_d_max * dt_hours
        if renewable_only_charging:
            max_c_series = [
                min(c_cap_mwh, max(0.0, st_re[t] - st_load[t])) for t in range(horizon)
            ]
        else:
            max_c_series = [c_cap_mwh] * horizon
        max_d_series = [d_cap_mwh] * horizon

        solver_out = solve_optimal_temporal_shift(
            {
                "net_load_mwh": st_net_load,
                "import_price_eur_mwh": import_price_by_zone[storage_zone],
                "export_price_eur_mwh": export_prices,
                "energy_capacity_mwh": e_cap,
                "min_soc_mwh": e_min,
                "initial_soc_mwh": e_init,
                "max_charge_mwh": max_c_series,
                "max_discharge_mwh": max_d_series,
                "charge_efficiency": eta_c,
                "discharge_efficiency": eta_d,
                "retention_per_step": alpha,
                "charge_cost_eur_mwh": storage_charge_cost,
                "discharge_cost_eur_mwh": storage_discharge_cost,
                "terminal_mode": raw_storage.get("terminal_mode", "free"),
                "terminal_soc_mwh": raw_storage.get("terminal_soc_mwh"),
                "terminal_min_soc_mwh": raw_storage.get("terminal_min_soc_mwh"),
                "terminal_max_soc_mwh": raw_storage.get("terminal_max_soc_mwh"),
            }
        )

        opt_soc_series = solver_out["soc_mwh"]
        opt_charge_series = solver_out["charge_mwh"]
        opt_discharge_series = solver_out["discharge_mwh"]
        base_soc_series = solver_out["baseline_soc_mwh"]
        base_charge_series = solver_out["baseline_charge_mwh"]
        base_discharge_series = solver_out["baseline_discharge_mwh"]
        storage_decoupled = bool(solver_out["decoupled"])

        opt_import_by_zone[storage_zone] = solver_out["grid_import_mwh"]
        opt_export_by_zone[storage_zone] = solver_out["surplus_export_mwh"]
        base_import_by_zone[storage_zone] = solver_out["baseline_grid_import_mwh"]
        base_export_by_zone[storage_zone] = solver_out["baseline_surplus_export_mwh"]

    # Fill non-storage zones with direct hourly balance (zero shifting)
    for z in load_zones_ordered:
        if z in opt_import_by_zone:
            continue
        z_load = load_by_zone[z]
        z_re = eligible_re_by_zone[z]
        z_imp = [max(0.0, z_load[t] - z_re[t]) for t in range(horizon)]
        z_exp = [max(0.0, z_re[t] - z_load[t]) for t in range(horizon)]
        opt_import_by_zone[z] = z_imp
        opt_export_by_zone[z] = z_exp
        base_import_by_zone[z] = list(z_imp)
        base_export_by_zone[z] = list(z_exp)

    # --- 5. Portfolio-wide hourly / monthly / annual GoO accounting ---
    base_unmatched_total = [
        math.fsum(base_import_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]
    opt_unmatched_total = [
        math.fsum(opt_import_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]
    base_surplus_total = [
        math.fsum(base_export_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]
    opt_surplus_total = [
        math.fsum(opt_export_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]
    portfolio_load_series = [
        math.fsum(load_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]
    portfolio_eligible_re_series = [
        math.fsum(eligible_re_by_zone[z][t] for z in load_zones_ordered)
        for t in range(horizon)
    ]

    # Exact baseline & optimized hourly 24/7 CFE accounting
    baseline_unmatched_mwh = math.fsum(base_unmatched_total)
    optimized_unmatched_mwh = math.fsum(opt_unmatched_total)
    baseline_surplus_mwh = math.fsum(base_surplus_total)
    optimized_surplus_mwh = math.fsum(opt_surplus_total)

    # Pure no-storage hourly matched energy: sum_t min(L_{z,t}, R_{z,t})
    raw_hourly_matched_mwh = math.fsum(
        min(load_by_zone[z][t], eligible_re_by_zone[z][t])
        for z in load_zones_ordered
        for t in range(horizon)
    )
    baseline_hourly_matched_mwh = max(0.0, total_load_mwh - baseline_unmatched_mwh)
    optimized_hourly_matched_mwh = max(0.0, total_load_mwh - optimized_unmatched_mwh)

    if total_load_mwh > 0.0:
        raw_hourly_cfe_score = min(
            1.0, max(0.0, raw_hourly_matched_mwh / total_load_mwh)
        )
        baseline_hourly_cfe_score = min(
            1.0, max(0.0, baseline_hourly_matched_mwh / total_load_mwh)
        )
        optimized_hourly_cfe_score = min(
            1.0, max(0.0, optimized_hourly_matched_mwh / total_load_mwh)
        )
    else:
        raw_hourly_cfe_score = 1.0
        baseline_hourly_cfe_score = 1.0
        optimized_hourly_cfe_score = 1.0

    # Monthly matching (RFNBO transitional rule) & monthly breakdown
    unique_months = sorted(set(month_indices))
    month_to_steps: dict[int, list[int]] = {m: [] for m in unique_months}
    for t, m_label in enumerate(month_indices):
        month_to_steps[m_label].append(t)

    monthly_matched_parts: list[float] = []
    monthly_breakdown: list[dict[str, Any]] = []
    for m_label in unique_months:
        m_steps = month_to_steps[m_label]
        m_load = math.fsum(portfolio_load_series[t] for t in m_steps)
        m_re = math.fsum(portfolio_eligible_re_series[t] for t in m_steps)
        m_matched = math.fsum(
            min(
                math.fsum(load_by_zone[z][t] for t in m_steps),
                math.fsum(eligible_re_by_zone[z][t] for t in m_steps),
            )
            for z in load_zones_ordered
        )
        m_base_unm = math.fsum(base_unmatched_total[t] for t in m_steps)
        m_opt_unm = math.fsum(opt_unmatched_total[t] for t in m_steps)
        m_base_hr_matched = max(0.0, m_load - m_base_unm)
        m_opt_hr_matched = max(0.0, m_load - m_opt_unm)

        if m_load > 0.0:
            m_score = min(1.0, max(0.0, m_matched / m_load))
            m_base_cfe = min(1.0, max(0.0, m_base_hr_matched / m_load))
            m_opt_cfe = min(1.0, max(0.0, m_opt_hr_matched / m_load))
        else:
            m_score = 1.0
            m_base_cfe = 1.0
            m_opt_cfe = 1.0

        monthly_matched_parts.append(m_matched)
        monthly_breakdown.append(
            {
                "month": m_label,
                "load_mwh": m_load,
                "eligible_renewable_mwh": m_re,
                "monthly_matched_mwh": m_matched,
                "hourly_matched_baseline_mwh": m_base_hr_matched,
                "hourly_matched_optimized_mwh": m_opt_hr_matched,
                "monthly_matching_score": m_score,
                "hourly_cfe_score_baseline": m_base_cfe,
                "hourly_cfe_score_optimized": m_opt_cfe,
                "greenwashing_gap_pp": (m_score - m_base_cfe) * 100.0,
            }
        )

    monthly_matched_mwh = math.fsum(monthly_matched_parts)
    monthly_matching_score = (
        min(1.0, max(0.0, monthly_matched_mwh / total_load_mwh))
        if total_load_mwh > 0.0
        else 1.0
    )

    # Annual volumetric matching (legacy Scope 2 market-based GoO matching)
    annual_matched_mwh = math.fsum(
        min(zone_load_totals[z], math.fsum(eligible_re_by_zone[z]))
        for z in load_zones_ordered
    )
    annual_volumetric_score = (
        min(1.0, max(0.0, annual_matched_mwh / total_load_mwh))
        if total_load_mwh > 0.0
        else 1.0
    )
    annual_re_to_load_ratio = (
        total_eligible_renewable_mwh / total_load_mwh if total_load_mwh > 0.0 else 0.0
    )

    # Greenwashing gaps (pre- and post-storage)
    hourly_vs_monthly_gap_baseline_pp = (
        monthly_matching_score - baseline_hourly_cfe_score
    ) * 100.0
    hourly_vs_monthly_gap_optimized_pp = (
        monthly_matching_score - optimized_hourly_cfe_score
    ) * 100.0
    hourly_vs_annual_gap_baseline_pp = (
        annual_volumetric_score - baseline_hourly_cfe_score
    ) * 100.0
    hourly_vs_annual_gap_optimized_pp = (
        annual_volumetric_score - optimized_hourly_cfe_score
    ) * 100.0
    cfe_uplift_pp = (optimized_hourly_cfe_score - baseline_hourly_cfe_score) * 100.0

    # --- 6. Emissions & itemized costs ---
    baseline_co2_t = math.fsum(
        base_import_by_zone[z][t] * (residual_ef_by_zone[z][t] / 1000.0)
        for z in load_zones_ordered
        for t in range(horizon)
    )
    optimized_co2_t = math.fsum(
        opt_import_by_zone[z][t] * (residual_ef_by_zone[z][t] / 1000.0)
        for z in load_zones_ordered
        for t in range(horizon)
    )
    avoided_co2_t = baseline_co2_t - optimized_co2_t

    base_cost_items_list: list[dict[str, float]] = []
    opt_cost_items_list: list[dict[str, float]] = []
    for z in load_zones_ordered:
        is_st = z == storage_zone
        base_cost_items_list.append(
            _compute_cost_breakdown(
                grid_import_mwh=base_import_by_zone[z],
                surplus_export_mwh=base_export_by_zone[z],
                charge_mwh=base_charge_series if is_st else [0.0] * horizon,
                discharge_mwh=base_discharge_series if is_st else [0.0] * horizon,
                wholesale_prices=wholesale_prices,
                export_prices=export_prices,
                carbon_cost_per_mwh=carbon_cost_per_mwh_by_zone[z],
                goo_penalty_eur_mwh=goo_penalty,
                charge_cost_eur_mwh=storage_charge_cost if is_st else 0.0,
                discharge_cost_eur_mwh=storage_discharge_cost if is_st else 0.0,
            )
        )
        opt_cost_items_list.append(
            _compute_cost_breakdown(
                grid_import_mwh=opt_import_by_zone[z],
                surplus_export_mwh=opt_export_by_zone[z],
                charge_mwh=opt_charge_series if is_st else [0.0] * horizon,
                discharge_mwh=opt_discharge_series if is_st else [0.0] * horizon,
                wholesale_prices=wholesale_prices,
                export_prices=export_prices,
                carbon_cost_per_mwh=carbon_cost_per_mwh_by_zone[z],
                goo_penalty_eur_mwh=goo_penalty,
                charge_cost_eur_mwh=storage_charge_cost if is_st else 0.0,
                discharge_cost_eur_mwh=storage_discharge_cost if is_st else 0.0,
            )
        )

    cost_keys = (
        "wholesale_import_cost_eur",
        "surplus_export_revenue_eur",
        "net_wholesale_cost_eur",
        "carbon_cost_eur",
        "goo_shortfall_cost_eur",
        "degradation_cost_eur",
        "total_cost_eur",
    )
    baseline_costs = {
        k: math.fsum(item[k] for item in base_cost_items_list) for k in cost_keys
    }
    optimized_costs = {
        k: math.fsum(item[k] for item in opt_cost_items_list) for k in cost_keys
    }

    baseline_cost_eur = baseline_costs["total_cost_eur"]
    optimized_cost_eur = optimized_costs["total_cost_eur"]
    cost_savings_eur = max(0.0, baseline_cost_eur - optimized_cost_eur)

    # Marginal Abatement Cost (MAC): net market + storage + CAPEX delta per avoided tCO2e
    net_econ_base = math.fsum(
        [
            baseline_costs["net_wholesale_cost_eur"],
            baseline_costs["degradation_cost_eur"],
        ]
    )
    net_econ_opt = math.fsum(
        [
            optimized_costs["net_wholesale_cost_eur"],
            optimized_costs["degradation_cost_eur"],
            storage_capex_eur,
        ]
    )
    net_abatement_cost_eur = net_econ_opt - net_econ_base
    effective_mac_eur_per_tco2: float | None = (
        net_abatement_cost_eur / avoided_co2_t
        if avoided_co2_t > _CO2_ABATEMENT_EPS
        else None
    )

    # --- 7. RFNBO & 24/7 CFE Compliance Assessment ---
    cfe_tol = 1e-9
    baseline_meets_cfe = baseline_hourly_cfe_score >= target_cfe - cfe_tol
    optimized_meets_cfe = optimized_hourly_cfe_score >= target_cfe - cfe_tol

    rfnbo_temporal_score = (
        optimized_hourly_cfe_score
        if rfnbo_temporal_mode == "hourly"
        else monthly_matching_score
    )
    rfnbo_reasons: list[str] = []
    if not require_additionality:
        rfnbo_reasons.append("additionality_rule_disabled")
    if not require_zone_match:
        rfnbo_reasons.append("bidding_zone_correlation_disabled")
    if rfnbo_temporal_score < rfnbo_target - cfe_tol:
        rfnbo_reasons.append(f"{rfnbo_temporal_mode}_matching_below_target")
    rfnbo_compliant = len(rfnbo_reasons) == 0

    total_charged_mwh = math.fsum(opt_charge_series)
    total_discharged_mwh = math.fsum(opt_discharge_series)
    if storage_zone is not None:
        st_re_z = eligible_re_by_zone[storage_zone]
        st_load_z = load_by_zone[storage_zone]
        grid_charge_series = [
            max(0.0, opt_charge_series[t] - max(0.0, st_re_z[t] - st_load_z[t]))
            for t in range(horizon)
        ]
        renewable_charge_series = [
            opt_charge_series[t] - grid_charge_series[t] for t in range(horizon)
        ]
    else:
        grid_charge_series = [0.0] * horizon
        renewable_charge_series = [0.0] * horizon

    result: dict[str, Any] = {
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "portfolio": {
            "total_load_mwh": total_load_mwh,
            "total_renewable_generation_mwh": total_renewable_generation_mwh,
            "total_eligible_renewable_mwh": total_eligible_renewable_mwh,
            "non_additional_generation_mwh": non_additional_generation_mwh,
            "additionality_ineligible_mwh": additionality_ineligible_mwh,
            "zone_mismatch_mwh": zone_mismatch_mwh,
            "total_ineligible_mwh": additionality_ineligible_mwh + zone_mismatch_mwh,
            "cross_zone_stranded_surplus_mwh": cross_zone_stranded_surplus_mwh,
            "ppa_fixed_cost_eur": ppa_fixed_cost_eur,
            "load_zones": list(load_zones_ordered),
            "sites": site_summaries,
            "assets": asset_summaries,
        },
        "accounting": {
            "raw_hourly_cfe_score": raw_hourly_cfe_score,
            "baseline_hourly_cfe_score": baseline_hourly_cfe_score,
            "optimized_hourly_cfe_score": optimized_hourly_cfe_score,
            "cfe_uplift_pp": cfe_uplift_pp,
            "monthly_matching_score": monthly_matching_score,
            "annual_volumetric_score": annual_volumetric_score,
            "annual_renewable_to_load_ratio": annual_re_to_load_ratio,
            "baseline_hourly_matched_mwh": baseline_hourly_matched_mwh,
            "optimized_hourly_matched_mwh": optimized_hourly_matched_mwh,
            "monthly_matched_mwh": monthly_matched_mwh,
            "annual_matched_mwh": annual_matched_mwh,
            "baseline_unmatched_residual_mwh": baseline_unmatched_mwh,
            "optimized_unmatched_residual_mwh": optimized_unmatched_mwh,
            "baseline_surplus_renewable_mwh": baseline_surplus_mwh,
            "optimized_surplus_renewable_mwh": optimized_surplus_mwh,
            "baseline_residual_emissions_tco2": baseline_co2_t,
            "optimized_residual_emissions_tco2": optimized_co2_t,
            "avoided_emissions_tco2": avoided_co2_t,
            "hourly_vs_monthly_greenwashing_gap_pp": hourly_vs_monthly_gap_baseline_pp,
            "post_storage_hourly_vs_monthly_gap_pp": hourly_vs_monthly_gap_optimized_pp,
            "hourly_vs_annual_greenwashing_gap_pp": hourly_vs_annual_gap_baseline_pp,
            "post_storage_hourly_vs_annual_gap_pp": hourly_vs_annual_gap_optimized_pp,
            "unmatched_volume_hidden_by_monthly_mwh": max(
                0.0, monthly_matched_mwh - baseline_hourly_matched_mwh
            ),
            "monthly_breakdown": monthly_breakdown,
        },
        "economics": {
            "baseline_cost_eur": baseline_cost_eur,
            "optimized_cost_eur": optimized_cost_eur,
            "cost_savings_eur": cost_savings_eur,
            "ppa_fixed_cost_eur": ppa_fixed_cost_eur,
            "storage_annualized_capex_eur": storage_capex_eur,
            "baseline_total_portfolio_cost_eur": baseline_cost_eur + ppa_fixed_cost_eur,
            "optimized_total_portfolio_cost_eur": math.fsum(
                [optimized_cost_eur, ppa_fixed_cost_eur, storage_capex_eur]
            ),
            "net_abatement_cost_eur": net_abatement_cost_eur,
            "effective_mac_eur_per_tco2": effective_mac_eur_per_tco2,
            "baseline_breakdown": baseline_costs,
            "optimized_breakdown": optimized_costs,
        },
        "storage_dispatch": {
            "enabled": raw_storage is not None,
            "bidding_zone": storage_zone,
            "renewable_only_charging": renewable_only_charging,
            "decoupled_regime": storage_decoupled,
            "total_charged_mwh": total_charged_mwh,
            "total_discharged_mwh": total_discharged_mwh,
            "renewable_charged_mwh": math.fsum(renewable_charge_series),
            "grid_charged_mwh": math.fsum(grid_charge_series),
            "initial_soc_mwh": opt_soc_series[0],
            "terminal_soc_mwh": opt_soc_series[-1],
            "baseline_terminal_soc_mwh": base_soc_series[-1],
        },
        "compliance": {
            "target_cfe_score": target_cfe,
            "baseline_meets_cfe_target": baseline_meets_cfe,
            "optimized_meets_cfe_target": optimized_meets_cfe,
            "cfe_gap_to_target_baseline_pp": max(
                0.0, (target_cfe - baseline_hourly_cfe_score) * 100.0
            ),
            "cfe_gap_to_target_optimized_pp": max(
                0.0, (target_cfe - optimized_hourly_cfe_score) * 100.0
            ),
            "rfnbo_temporal_mode": rfnbo_temporal_mode,
            "rfnbo_target_score": rfnbo_target,
            "rfnbo_temporal_score_optimized": rfnbo_temporal_score,
            "require_additionality": require_additionality,
            "require_bidding_zone_match": require_zone_match,
            "all_contracted_assets_additional": non_additional_generation_mwh == 0.0,
            "all_contracted_assets_zone_matched": physical_zone_unmatched_mwh == 0.0,
            "rfnbo_compliant": rfnbo_compliant,
            "rfnbo_non_compliance_reasons": rfnbo_reasons,
        },
    }

    if include_timeseries:
        result["timeseries"] = {
            "month_indices": month_indices,
            "portfolio_load_mwh": portfolio_load_series,
            "portfolio_eligible_renewable_mwh": portfolio_eligible_re_series,
            "baseline_unmatched_mwh": base_unmatched_total,
            "optimized_unmatched_mwh": opt_unmatched_total,
            "baseline_surplus_mwh": base_surplus_total,
            "optimized_surplus_mwh": opt_surplus_total,
            "storage_soc_mwh": opt_soc_series,
            "storage_charge_mwh": opt_charge_series,
            "storage_discharge_mwh": opt_discharge_series,
            "storage_renewable_charge_mwh": renewable_charge_series,
            "storage_grid_charge_mwh": grid_charge_series,
            "baseline_storage_soc_mwh": base_soc_series,
        }

    return result
