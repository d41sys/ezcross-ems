"""
Power quality, harmonic distortion, transformer K-factor derating, and reactive /
Active Power Filter (APF) compensation calculation engine.

Implements:
- IEEE 519-2022 / IEC 61000-3-6 harmonic distortion evaluation (TDD, THD_I, THD_V,
  per-order odd/even IHD limits across voltage classes and I_sc / I_L tiers,
  with 95th-percentile and peak compliance reporting).
- IEEE C57.110 transformer K-factor, harmonic loss factor (F_HL), eddy-current
  loss multiplier, maximum permissible RMS current derating (I_max_pu), and
  derated kVA overload tracking.
- European DSO reactive-power tan(phi) excess billing (asymmetric inductive and
  capacitive limits), feeder I^2*R ohmic losses, apparent-power peak demand
  charges, and coordinated mitigation via switched capacitor banks, continuous
  4-quadrant STATCOM / inverters, and Active Power Filters (APFs).

All functions are pure and side-effect free: stdlib-only, zero DB/IO access,
dict in / dict out, full type hints, and math.fsum multi-step accumulation.
"""

from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Module-level default constants (IEEE 519-2022 / IEEE C57.110 / EU DSO)
# ---------------------------------------------------------------------------
_SQRT3: float = math.sqrt(3.0)
_DEFAULT_X_OVER_R: float = 5.0
_DEFAULT_STEP_HOURS: float = 1.0
_DEFAULT_TRANSFORMER_PEC_R: float = 0.15
_DEFAULT_TAN_PHI_INDUCTIVE_LIMIT: float = 0.33  # ~cos(phi) = 0.95
_DEFAULT_TAN_PHI_CAPACITIVE_LIMIT: float = 0.0
_DEFAULT_APF_EFFICIENCY: float = 0.95
_DEFAULT_APF_MODE: str = "proportional"
_VALID_APF_MODES: frozenset[str] = frozenset({"proportional", "k_factor_priority"})
_EVEN_HARMONIC_FACTOR: float = 0.25

# IEEE 519-2022 Table 2: Systems 120 V through 69 kV
# Rows: (tier_label, isc_il_upper_bound_exclusive, h<11, 11<=h<17, 17<=h<23, 23<=h<35, 35<=h, TDD)
_IEEE519_TABLE_2: tuple[
    tuple[str, float, float, float, float, float, float, float], ...
] = (
    ("<20", 20.0, 4.0, 2.0, 1.5, 0.6, 0.3, 5.0),
    ("20-50", 50.0, 7.0, 3.5, 2.5, 1.0, 0.5, 8.0),
    ("50-100", 100.0, 10.0, 4.5, 4.0, 1.5, 0.7, 12.0),
    ("100-1000", 1000.0, 12.0, 5.5, 5.0, 2.0, 1.0, 15.0),
    (">=1000", math.inf, 15.0, 7.0, 6.0, 2.5, 1.4, 20.0),
)

# IEEE 519-2022 Table 4: Systems > 161 kV
_IEEE519_TABLE_4: tuple[
    tuple[str, float, float, float, float, float, float, float], ...
] = (
    ("<25", 25.0, 1.0, 0.5, 0.38, 0.15, 0.1, 1.5),
    ("25-50", 50.0, 2.0, 1.0, 0.75, 0.3, 0.15, 2.5),
    (">=50", math.inf, 3.0, 1.5, 1.15, 0.45, 0.22, 3.75),
)


# ---------------------------------------------------------------------------
# Numeric & validation helpers
# ---------------------------------------------------------------------------
def _tol(scale: float) -> float:
    """Return magnitude-scaled numeric tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _require_finite_float(
    value: Any,
    name: str,
    *,
    allow_zero: bool = True,
    allow_negative: bool = False,
) -> float:
    """Validate that value is a non-bool finite real number within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if not allow_negative and out < 0.0:
        raise ValueError(f"{name} must be >= 0, got {out}")
    if not allow_zero and out == 0.0:
        raise ValueError(f"{name} must be > 0, got {out}")
    return out


def _require_strict_int(value: Any, name: str, *, min_value: int = 0) -> int:
    """Validate that value is a non-bool integer >= min_value."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    if value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    """Validate that value is strictly a boolean."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _require_float_series(
    value: Any,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = True,
) -> list[float]:
    """Validate a non-empty list/tuple of finite floats."""
    if not isinstance(value, (list, tuple)) or len(value) == 0:
        raise ValueError(f"{name} must be a non-empty sequence of finite numbers")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(
            f"{name} length ({len(value)}) does not match expected length ({expected_len})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                allow_zero=True,
                allow_negative=allow_negative,
            )
        )
    return out


def _percentile(values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) without third-party libs."""
    n = len(values)
    if n == 0:
        return 0.0
    ordered = sorted(values)
    if n == 1:
        return ordered[0]
    pos = (pct / 100.0) * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


# ---------------------------------------------------------------------------
# IEEE 519-2022 limit lookup helpers
# ---------------------------------------------------------------------------
def ieee519_voltage_limits(v_ll_kv: float) -> dict[str, Any]:
    """Return IEEE 519-2022 Table 1 voltage distortion limits for a PCC voltage.

    Args:
        v_ll_kv: Nominal 3-phase line-to-line RMS voltage at PCC (kV, > 0).

    Returns:
        Dict with ``voltage_class``, ``v_ll_kv``, ``ihd_limit_pct``, and ``thd_limit_pct``.
    """
    v_kv = _require_finite_float(v_ll_kv, "v_ll_kv", allow_zero=False)
    if v_kv <= 1.0:
        v_class, ihd_lim, thd_lim = "LV_LE_1KV", 5.0, 8.0
    elif v_kv <= 69.0:
        v_class, ihd_lim, thd_lim = "MV_1_TO_69KV", 3.0, 5.0
    elif v_kv <= 161.0:
        v_class, ihd_lim, thd_lim = "HV_69_TO_161KV", 1.5, 2.5
    else:
        v_class, ihd_lim, thd_lim = "EHV_GT_161KV", 1.0, 1.5
    return {
        "voltage_class": v_class,
        "v_ll_kv": v_kv,
        "ihd_limit_pct": ihd_lim,
        "thd_limit_pct": thd_lim,
    }


def ieee519_current_limits(
    isc_over_il: float,
    v_ll_kv: float = 0.4,
) -> dict[str, Any]:
    """Return IEEE 519-2022 Tables 2/3/4 current distortion limits.

    Args:
        isc_over_il: Short-circuit ratio I_sc / I_L at PCC (> 0).
        v_ll_kv: Nominal 3-phase line-to-line RMS voltage at PCC (kV, > 0).

    Returns:
        Dict with ``table``, ``isc_over_il``, ``isc_tier``, ``odd_limits_pct``,
        ``even_limit_factor`` (0.25), and ``tdd_limit_pct``.
    """
    ratio = _require_finite_float(isc_over_il, "isc_over_il", allow_zero=False)
    v_kv = _require_finite_float(v_ll_kv, "v_ll_kv", allow_zero=False)

    if v_kv <= 69.0:
        table_name = "TABLE_2_LE_69KV"
        table_rows = _IEEE519_TABLE_2
        scale = 1.0
    elif v_kv <= 161.0:
        table_name = "TABLE_3_69_TO_161KV"
        table_rows = _IEEE519_TABLE_2
        scale = 0.5
    else:
        table_name = "TABLE_4_GT_161KV"
        table_rows = _IEEE519_TABLE_4
        scale = 1.0

    selected = table_rows[-1]
    for row in table_rows:
        bound = row[1]
        if math.isfinite(bound) and ratio < bound - _tol(bound):
            selected = row
            break

    tier, _, b1, b2, b3, b4, b5, tdd = selected
    return {
        "table": table_name,
        "isc_over_il": ratio,
        "isc_tier": tier,
        "odd_limits_pct": {
            "h_lt_11": b1 * scale,
            "h_11_to_16": b2 * scale,
            "h_17_to_22": b3 * scale,
            "h_23_to_34": b4 * scale,
            "h_ge_35": b5 * scale,
        },
        "even_limit_factor": _EVEN_HARMONIC_FACTOR,
        "tdd_limit_pct": tdd * scale,
    }


def ieee519_order_current_limit_pct(order: int, limits: dict[str, Any]) -> float:
    """Return IEEE 519-2022 IHD current limit (%) for harmonic order h >= 2.

    Even harmonics are limited to 25% of the odd-order limit for their band.

    Args:
        order: Integer harmonic order >= 2.
        limits: Output dict from ``ieee519_current_limits``.

    Returns:
        Permissible individual harmonic current distortion in % of I_L.
    """
    h = _require_strict_int(order, "order", min_value=2)
    odd_limits: dict[str, float] = limits["odd_limits_pct"]
    if h < 11:
        base_limit = float(odd_limits["h_lt_11"])
    elif h < 17:
        base_limit = float(odd_limits["h_11_to_16"])
    elif h < 23:
        base_limit = float(odd_limits["h_17_to_22"])
    elif h < 35:
        base_limit = float(odd_limits["h_23_to_34"])
    else:
        base_limit = float(odd_limits["h_ge_35"])

    if h % 2 == 0:
        return base_limit * float(
            limits.get("even_limit_factor", _EVEN_HARMONIC_FACTOR)
        )
    return base_limit


# ---------------------------------------------------------------------------
# Transformer K-factor & IEEE C57.110 derating
# ---------------------------------------------------------------------------
def calculate_transformer_k_factor(
    fundamental_current_a: float,
    harmonic_currents_a: dict[int, float],
    rated_kva: float | None = None,
    pec_r: float = _DEFAULT_TRANSFORMER_PEC_R,
) -> dict[str, Any]:
    """Compute transformer K-factor, F_HL, eddy-current multiplier, and IEEE C57.110 derating.

    Args:
        fundamental_current_a: Fundamental RMS line current I_1 (A, >= 0).
        harmonic_currents_a: Mapping of harmonic order h (>= 2) to RMS current I_h (A, >= 0).
        rated_kva: Optional transformer nameplate rating (kVA, > 0).
        pec_r: Rated eddy-current loss factor P_EC_R (p.u. of rated I^2*R loss, >= 0).

    Returns:
        Dict containing ``i_fundamental_a``, ``i_harmonic_rms_a``, ``i_rms_a``,
        ``k_factor``, ``f_hl``, ``pec_r``, ``eddy_loss_multiplier``, ``i_max_pu``,
        ``rated_kva``, and ``derated_kva``.
    """
    i1 = _require_finite_float(fundamental_current_a, "fundamental_current_a")
    pec = _require_finite_float(pec_r, "pec_r")
    s_rated = (
        _require_finite_float(rated_kva, "rated_kva", allow_zero=False)
        if rated_kva is not None
        else None
    )
    if not isinstance(harmonic_currents_a, dict):
        raise ValueError(
            "harmonic_currents_a must be a dict mapping order -> current (A)"
        )

    harm_sq_terms: list[float] = []
    weighted_sq_terms: list[float] = [i1 * i1]
    for order, raw_ih in sorted(harmonic_currents_a.items()):
        h = _require_strict_int(order, "harmonic order", min_value=2)
        ih = _require_finite_float(raw_ih, f"harmonic_currents_a[{h}]")
        ih_sq = ih * ih
        harm_sq_terms.append(ih_sq)
        weighted_sq_terms.append((h * h) * ih_sq)

    i_harm_sq = math.fsum(harm_sq_terms)
    i_harm_rms = math.sqrt(i_harm_sq)
    i_rms_sq = i1 * i1 + i_harm_sq
    i_rms = math.sqrt(i_rms_sq)

    if i_rms_sq > 0.0:
        weighted_sum = math.fsum(weighted_sq_terms)
        k_factor = weighted_sum / i_rms_sq
        f_hl = k_factor
    else:
        k_factor = 1.0
        f_hl = 1.0

    eddy_mult = 1.0 + f_hl * pec
    i_max_pu = math.sqrt((1.0 + pec) / eddy_mult)
    derated_kva = s_rated * i_max_pu if s_rated is not None else None

    return {
        "i_fundamental_a": i1,
        "i_harmonic_rms_a": i_harm_rms,
        "i_rms_a": i_rms,
        "k_factor": k_factor,
        "f_hl": f_hl,
        "pec_r": pec,
        "eddy_loss_multiplier": eddy_mult,
        "i_max_pu": i_max_pu,
        "rated_kva": s_rated,
        "derated_kva": derated_kva,
    }


# ---------------------------------------------------------------------------
# Internal optimization helpers (APF + Reactive compensation)
# ---------------------------------------------------------------------------
def _apply_apf_step(
    step_ihs: list[float],
    orders: tuple[int, ...],
    apf_max_current_a: float,
    apf_efficiency: float,
    apf_mode: str,
) -> tuple[list[float], float, bool]:
    """Compute post-APF harmonic currents for one timestep.

    Both ``proportional`` and ``k_factor_priority`` guarantee per-order attenuation
    (0 <= I_h_comp <= I_h), RMS budget compliance (I_apf <= apf_max_current_a),
    and K-factor monotonicity (K_comp <= K_base via Chebyshev's sum inequality).
    """
    m = len(orders)
    if m == 0 or apf_max_current_a <= 0.0:
        return list(step_ihs), 0.0, False

    if apf_mode == "proportional":
        harm_sq = math.fsum(ih * ih for ih in step_ihs)
        if harm_sq <= 0.0:
            return list(step_ihs), 0.0, False
        i_harm = math.sqrt(harm_sq)
        ideal_cancel = apf_efficiency * i_harm
        if ideal_cancel <= apf_max_current_a:
            frac = apf_efficiency
            i_apf = ideal_cancel
            saturated = False
        else:
            frac = apf_max_current_a / i_harm
            i_apf = apf_max_current_a
            saturated = True
        keep = 1.0 - frac
        return [ih * keep for ih in step_ihs], i_apf, saturated

    # k_factor_priority: exact KKT minimization of sum(h^2 * (I_h - delta_h)^2)
    # subject to 0 <= delta_h <= eta * I_h and sum(delta_h^2) <= apf_max_current_a^2.
    # Optimal solution: delta_h(lam) = min(eta, h^2 / (h^2 + lam)) * I_h.
    harm_sq = math.fsum(ih * ih for ih in step_ihs)
    if harm_sq <= 0.0:
        return list(step_ihs), 0.0, False

    i_harm = math.sqrt(harm_sq)
    ideal_cancel = apf_efficiency * i_harm
    if ideal_cancel <= apf_max_current_a:
        keep = 1.0 - apf_efficiency
        return [ih * keep for ih in step_ihs], ideal_cancel, False

    budget_sq = apf_max_current_a * apf_max_current_a
    h_sq = [h * h for h in orders]
    lam_lo = 0.0
    lam_hi = float(h_sq[-1]) * (i_harm / apf_max_current_a)
    while True:
        used_hi = math.fsum(
            (min(apf_efficiency, h_sq[j] / (h_sq[j] + lam_hi)) * step_ihs[j]) ** 2
            for j in range(m)
        )
        if used_hi <= budget_sq:
            break
        lam_hi *= 2.0

    for _ in range(60):
        lam_mid = 0.5 * (lam_lo + lam_hi)
        used_mid = math.fsum(
            (min(apf_efficiency, h_sq[j] / (h_sq[j] + lam_mid)) * step_ihs[j]) ** 2
            for j in range(m)
        )
        if used_mid > budget_sq:
            lam_lo = lam_mid
        else:
            lam_hi = lam_mid

    # Use lam_hi (upper bracket) so sqrt(sum(delta_h^2)) <= apf_max_current_a strictly
    lam_opt = lam_hi
    deltas = [
        min(apf_efficiency, h_sq[j] / (h_sq[j] + lam_opt)) * step_ihs[j]
        for j in range(m)
    ]
    comp_ihs = [max(0.0, step_ihs[j] - deltas[j]) for j in range(m)]
    i_apf = math.sqrt(math.fsum(d * d for d in deltas))
    return comp_ihs, i_apf, True


def _step_reactive_cost(
    q_net: float,
    q_cap: float,
    q_statcom: float,
    q_ind_lim: float,
    q_cap_lim: float,
    a_quad: float,
    r_ind: float,
    r_cap: float,
    b_cap: float,
    b_stat: float,
) -> float:
    """Evaluate variable per-step reactive + feeder-Q + compensation-loss cost (EUR)."""
    cost = a_quad * q_net * q_net
    if q_net > q_ind_lim:
        cost += r_ind * (q_net - q_ind_lim)
    elif q_net < -q_cap_lim:
        cost += r_cap * (-q_net - q_cap_lim)
    if q_cap > 0.0:
        cost += b_cap * q_cap
    if q_statcom != 0.0:
        cost += b_stat * abs(q_statcom)
    return cost


def _best_statcom_for_cap(
    q_load: float,
    q_cap: float,
    statcom_max_kvar: float,
    q_ind_lim: float,
    q_cap_lim: float,
    a_quad: float,
    r_ind: float,
    r_cap: float,
    b_cap: float,
    b_stat: float,
    q_abs_cap: float | None = None,
) -> tuple[bool, float, float, float]:
    """Exact 1-D convex minimization over q_statcom for fixed capacitor injection.

    Returns ``(feasible, cost, q_net, q_statcom)``.
    """
    q0 = q_load - q_cap
    lo = q0 - statcom_max_kvar
    hi = q0 + statcom_max_kvar

    if q_abs_cap is not None:
        lo = max(lo, -q_abs_cap)
        hi = min(hi, q_abs_cap)
        if lo > hi + _tol(max(1.0, q_abs_cap)):
            return False, math.inf, q0, 0.0
        if lo > hi:
            mid = 0.5 * (lo + hi)
            lo = mid
            hi = mid

    if lo == hi:
        q_net = lo
        q_stat = q0 - q_net
        c = _step_reactive_cost(
            q_net,
            q_cap,
            q_stat,
            q_ind_lim,
            q_cap_lim,
            a_quad,
            r_ind,
            r_cap,
            b_cap,
            b_stat,
        )
        return True, c, q_net, q_stat

    # Exact candidate set: endpoints, piecewise-linear kinks, 0, and quadratic stationary points
    candidates: list[float] = [lo, hi]
    for kink in (0.0, q0, q_ind_lim, -q_cap_lim):
        if lo < kink < hi:
            candidates.append(kink)

    if a_quad > 0.0:
        inv_2a = 0.5 / a_quad
        for sb in (-b_stat, b_stat):
            for sr in (-r_cap, 0.0, r_ind):
                q_star = -(sb + sr) * inv_2a
                if lo < q_star < hi:
                    candidates.append(q_star)

    best_cost = math.inf
    best_q = q0
    best_q_stat = 0.0
    for cand in candidates:
        q_stat = q0 - cand
        c = _step_reactive_cost(
            cand,
            q_cap,
            q_stat,
            q_ind_lim,
            q_cap_lim,
            a_quad,
            r_ind,
            r_cap,
            b_cap,
            b_stat,
        )
        tol_c = _tol(max(1.0, abs(best_cost) if math.isfinite(best_cost) else 1.0))
        if c < best_cost - tol_c:
            best_cost = c
            best_q = cand
            best_q_stat = q_stat
        elif abs(c - best_cost) <= tol_c:
            # Tie-break: lower |q_net|, then lower total reactive effort
            if abs(cand) < abs(best_q) - _tol(max(1.0, abs(best_q))):
                best_cost = c
                best_q = cand
                best_q_stat = q_stat
            elif abs(abs(cand) - abs(best_q)) <= _tol(max(1.0, abs(best_q))):
                if abs(q_stat) < abs(best_q_stat) - _tol(max(1.0, abs(best_q_stat))):
                    best_cost = c
                    best_q = cand
                    best_q_stat = q_stat

    return True, best_cost, best_q, best_q_stat


def _solve_step_reactive(
    q_load: float,
    cap_step_kvar: float,
    cap_num_steps: int,
    statcom_max_kvar: float,
    q_ind_lim: float,
    q_cap_lim: float,
    a_quad: float,
    r_ind: float,
    r_cap: float,
    b_cap: float,
    b_stat: float,
    q_abs_cap: float | None = None,
) -> tuple[bool, float, int, float, float]:
    """Find globally optimal (cap_steps, q_statcom) for one timestep.

    Returns ``(feasible, cost, cap_steps, q_net, q_statcom)``.
    """
    if cap_num_steps == 0 or cap_step_kvar == 0.0:
        feas, c, q_net, q_stat = _best_statcom_for_cap(
            q_load,
            0.0,
            statcom_max_kvar,
            q_ind_lim,
            q_cap_lim,
            a_quad,
            r_ind,
            r_cap,
            b_cap,
            b_stat,
            q_abs_cap=q_abs_cap,
        )
        return feas, c, 0, q_net, q_stat

    def eval_k(k: int) -> tuple[bool, float, float, float]:
        return _best_statcom_for_cap(
            q_load,
            k * cap_step_kvar,
            statcom_max_kvar,
            q_ind_lim,
            q_cap_lim,
            a_quad,
            r_ind,
            r_cap,
            b_cap,
            b_stat,
            q_abs_cap=q_abs_cap,
        )

    # Determine feasible integer range of k when q_abs_cap is active
    k_lo = 0
    k_hi = cap_num_steps
    if q_abs_cap is not None:
        # Need q_load - k * cap_step in [-(q_abs_cap + statcom), +(q_abs_cap + statcom)]
        reach = q_abs_cap + statcom_max_kvar
        k_min_f = (q_load - reach) / cap_step_kvar
        k_max_f = (q_load + reach) / cap_step_kvar
        k_lo = max(0, math.ceil(k_min_f - 1e-12))
        k_hi = min(cap_num_steps, math.floor(k_max_f + 1e-12))
        if k_lo > k_hi:
            return False, math.inf, 0, q_load, 0.0

    # Candidate k values: enumerate directly when small, ternary search + anchors when large
    k_candidates: set[int] = set()
    if k_hi - k_lo <= 20:
        k_candidates.update(range(k_lo, k_hi + 1))
    else:
        lo_s, hi_s = k_lo, k_hi
        while hi_s - lo_s > 4:
            m1 = lo_s + (hi_s - lo_s) // 3
            m2 = hi_s - (hi_s - lo_s) // 3
            _, c1, _, _ = eval_k(m1)
            _, c2, _, _ = eval_k(m2)
            if c1 <= c2:
                hi_s = m2
            else:
                lo_s = m1
        k_candidates.update(range(lo_s, hi_s + 1))
        k_candidates.add(k_lo)
        k_candidates.add(k_hi)
        for target_q in (0.0, q_ind_lim, -q_cap_lim):
            k_approx = int(round((q_load - target_q) / cap_step_kvar))
            for dk in (-1, 0, 1):
                kc = k_approx + dk
                if k_lo <= kc <= k_hi:
                    k_candidates.add(kc)

    best_feas = False
    best_cost = math.inf
    best_k = 0
    best_q = q_load
    best_q_stat = 0.0
    for k in sorted(k_candidates):
        feas, c, q_net, q_stat = eval_k(k)
        if not feas:
            continue
        tol_c = _tol(max(1.0, abs(best_cost) if math.isfinite(best_cost) else 1.0))
        if not best_feas or c < best_cost - tol_c:
            best_feas = True
            best_cost = c
            best_k = k
            best_q = q_net
            best_q_stat = q_stat
        elif abs(c - best_cost) <= tol_c:
            if abs(q_net) < abs(best_q) - _tol(max(1.0, abs(best_q))):
                best_cost = c
                best_k = k
                best_q = q_net
                best_q_stat = q_stat
            elif abs(abs(q_net) - abs(best_q)) <= _tol(max(1.0, abs(best_q))):
                effort = k * cap_step_kvar + abs(q_stat)
                best_effort = best_k * cap_step_kvar + abs(best_q_stat)
                if effort < best_effort - _tol(max(1.0, best_effort)):
                    best_cost = c
                    best_k = k
                    best_q = q_net
                    best_q_stat = q_stat

    return best_feas, best_cost, best_k, best_q, best_q_stat


def _min_abs_q_achievable(
    q_load: float,
    cap_step_kvar: float,
    cap_num_steps: int,
    statcom_max_kvar: float,
) -> float:
    """Return the minimum achievable |q_net| given capacitor steps and STATCOM."""
    if cap_num_steps == 0 or cap_step_kvar == 0.0:
        return max(0.0, abs(q_load) - statcom_max_kvar)
    if q_load <= 0.0:
        return max(0.0, (-q_load) - statcom_max_kvar)
    k_lo = max(0, min(cap_num_steps, math.floor(q_load / cap_step_kvar)))
    k_hi = max(0, min(cap_num_steps, math.ceil(q_load / cap_step_kvar)))
    rem_lo = abs(q_load - k_lo * cap_step_kvar)
    rem_hi = abs(q_load - k_hi * cap_step_kvar)
    return max(0.0, min(rem_lo, rem_hi) - statcom_max_kvar)


# ---------------------------------------------------------------------------
# Scenario evaluation helper (shared identically by baseline & compensated)
# ---------------------------------------------------------------------------
def _evaluate_scenario(
    p_kw: list[float],
    q_kvar: list[float],
    harm_by_order: list[list[float]],
    orders: tuple[int, ...],
    z_h_ohms: tuple[float, ...],
    h_sq_tuple: tuple[int, ...],
    v_ll_kv: float,
    v_ln_v: float,
    i_demand_a: float,
    r_feeder_ohm: float,
    step_hours: float,
    tan_phi_ind: float,
    tan_phi_cap: float,
    pen_ind_rate: float,
    pen_cap_rate: float,
    energy_prices: list[float],
    demand_charge_eur_per_kva: float,
    voltage_limits: dict[str, Any],
    current_limits: dict[str, Any],
    ihd_i_limit_tuple: tuple[float, ...],
    transformer_rated_kva: float | None,
    transformer_pec_r: float,
    comp_loss_kw_series: list[float],
    apf_loss_kw_series: list[float],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, float]]:
    """Evaluate all power quality, IEEE 519, K-factor, energy, and cost KPIs."""
    n = len(p_kw)
    m = len(orders)
    sqrt3_v_ll = _SQRT3 * v_ll_kv
    inv_sqrt3_v_ll = 1.0 / sqrt3_v_ll
    inv_v_ln = 1.0 / v_ln_v
    inv_i_demand = (1.0 / i_demand_a) if i_demand_a > 0.0 else 0.0
    feeder_coeff_kw = 3.0 * r_feeder_ohm / 1000.0
    thd_v_lim = float(voltage_limits["thd_limit_pct"])
    ihd_v_lim = float(voltage_limits["ihd_limit_pct"])
    tdd_lim = float(current_limits["tdd_limit_pct"])
    pec_r = transformer_pec_r
    one_plus_pec = 1.0 + pec_r

    # Per-step output series
    i1_series: list[float] = [0.0] * n
    i_rms_series: list[float] = [0.0] * n
    thd_i_series: list[float] = [0.0] * n
    tdd_series: list[float] = [0.0] * n
    thd_v_series: list[float] = [0.0] * n
    max_ihd_v_series: list[float] = [0.0] * n
    disp_pf_series: list[float] = [0.0] * n
    true_pf_series: list[float] = [0.0] * n
    d_kva_series: list[float] = [0.0] * n
    s_total_series: list[float] = [0.0] * n
    k_factor_series: list[float] = [0.0] * n
    f_hl_series: list[float] = [0.0] * n
    i_max_pu_series: list[float] = [0.0] * n
    s_derated_series: list[float] = [0.0] * n
    feeder_loss_kw_series: list[float] = [0.0] * n
    q_excess_ind_series: list[float] = [0.0] * n
    q_excess_cap_series: list[float] = [0.0] * n
    reactive_penalty_series: list[float] = [0.0] * n
    feeder_loss_cost_series: list[float] = [0.0] * n
    comp_loss_cost_series: list[float] = [0.0] * n
    apf_loss_cost_series: list[float] = [0.0] * n
    overload_kva_series: list[float] = [0.0] * n

    ihd_i_series_by_order: list[list[float]] = [[0.0] * n for _ in range(m)]
    ihd_v_series_by_order: list[list[float]] = [[0.0] * n for _ in range(m)]

    # Accumulators
    active_import_terms: list[float] = []
    active_export_terms: list[float] = []
    reactive_ind_terms: list[float] = []
    reactive_cap_terms: list[float] = []

    v_thd_viol_steps = 0
    v_ihd_viol_steps = 0
    i_tdd_viol_steps = 0
    i_ihd_viol_steps = 0
    any_viol_steps = 0
    overload_steps = 0
    peak_loading_rated = 0.0
    peak_loading_derated = 0.0
    max_s_err = 0.0

    for t in range(n):
        pt = p_kw[t]
        qt = q_kvar[t]
        abs_pt = abs(pt)
        s1_kva = math.hypot(pt, qt)
        i1 = s1_kva * inv_sqrt3_v_ll
        i1_sq = i1 * i1

        if pt >= 0.0:
            active_import_terms.append(pt * step_hours)
        else:
            active_export_terms.append((-pt) * step_hours)
        if qt >= 0.0:
            reactive_ind_terms.append(qt * step_hours)
        else:
            reactive_cap_terms.append((-qt) * step_hours)

        # Harmonic sums for step t
        ih_sq_sum = 0.0
        vh_sq_sum = 0.0
        weighted_ih_sq_sum = i1_sq
        step_max_ihd_v = 0.0
        step_v_ihd_viol = False
        step_i_ihd_viol = False

        for j in range(m):
            ih = harm_by_order[j][t]
            ih_sq = ih * ih
            ih_sq_sum += ih_sq
            weighted_ih_sq_sum += h_sq_tuple[j] * ih_sq

            ihd_i = 100.0 * ih * inv_i_demand if inv_i_demand > 0.0 else 0.0
            ihd_i_series_by_order[j][t] = ihd_i
            if ihd_i > ihd_i_limit_tuple[j] + _tol(ihd_i_limit_tuple[j]):
                step_i_ihd_viol = True

            vh = ih * z_h_ohms[j]
            vh_sq_sum += vh * vh
            ihd_v = 100.0 * vh * inv_v_ln
            ihd_v_series_by_order[j][t] = ihd_v
            if ihd_v > step_max_ihd_v:
                step_max_ihd_v = ihd_v
            if ihd_v > ihd_v_lim + _tol(ihd_v_lim):
                step_v_ihd_viol = True

        i_harm_rms = math.sqrt(ih_sq_sum)
        i_rms_sq = i1_sq + ih_sq_sum
        i_rms = math.sqrt(i_rms_sq)

        thd_i = (100.0 * i_harm_rms / i1) if i1 > 0.0 else 0.0
        tdd = (100.0 * i_harm_rms * inv_i_demand) if inv_i_demand > 0.0 else 0.0
        thd_v = 100.0 * math.sqrt(vh_sq_sum) * inv_v_ln

        step_v_thd_viol = thd_v > thd_v_lim + _tol(thd_v_lim)
        step_i_tdd_viol = tdd > tdd_lim + _tol(tdd_lim)
        if step_v_thd_viol:
            v_thd_viol_steps += 1
        if step_v_ihd_viol:
            v_ihd_viol_steps += 1
        if step_i_tdd_viol:
            i_tdd_viol_steps += 1
        if step_i_ihd_viol:
            i_ihd_viol_steps += 1
        if step_v_thd_viol or step_v_ihd_viol or step_i_tdd_viol or step_i_ihd_viol:
            any_viol_steps += 1

        # Distortion power & apparent power
        d_kva = sqrt3_v_ll * i_harm_rms
        s_total = math.sqrt(pt * pt + qt * qt + d_kva * d_kva)
        s_from_i = sqrt3_v_ll * i_rms
        s_err = abs(s_total - s_from_i)
        if s_err > max_s_err:
            max_s_err = s_err

        disp_pf = (abs_pt / s1_kva) if s1_kva > 0.0 else 1.0
        true_pf = (abs_pt / s_total) if s_total > 0.0 else 1.0

        # Transformer K-factor & IEEE C57.110 derating
        if i_rms_sq > 0.0:
            k_val = weighted_ih_sq_sum / i_rms_sq
            f_hl_val = k_val
        else:
            k_val = 1.0
            f_hl_val = 1.0
        i_max_pu = math.sqrt(one_plus_pec / (1.0 + f_hl_val * pec_r))

        if transformer_rated_kva is not None:
            s_der = transformer_rated_kva * i_max_pu
            s_derated_series[t] = s_der
            load_rated = s_total / transformer_rated_kva
            load_der = s_total / s_der
            if load_rated > peak_loading_rated:
                peak_loading_rated = load_rated
            if load_der > peak_loading_derated:
                peak_loading_derated = load_der
            if s_total > s_der + _tol(s_der):
                overload_steps += 1
                overload_kva_series[t] = s_total - s_der

        # Feeder loss & DSO reactive excess
        p_feeder = feeder_coeff_kw * i_rms_sq
        if qt > 0.0:
            q_ex_ind = max(0.0, qt - abs_pt * tan_phi_ind)
            q_ex_cap = 0.0
        elif qt < 0.0:
            q_ex_ind = 0.0
            q_ex_cap = max(0.0, (-qt) - abs_pt * tan_phi_cap)
        else:
            q_ex_ind = 0.0
            q_ex_cap = 0.0

        e_price = energy_prices[t]
        pen_eur = (q_ex_ind * pen_ind_rate + q_ex_cap * pen_cap_rate) * step_hours
        feeder_eur = p_feeder * step_hours * e_price
        comp_eur = comp_loss_kw_series[t] * step_hours * e_price
        apf_eur = apf_loss_kw_series[t] * step_hours * e_price

        i1_series[t] = i1
        i_rms_series[t] = i_rms
        thd_i_series[t] = thd_i
        tdd_series[t] = tdd
        thd_v_series[t] = thd_v
        max_ihd_v_series[t] = step_max_ihd_v
        disp_pf_series[t] = disp_pf
        true_pf_series[t] = true_pf
        d_kva_series[t] = d_kva
        s_total_series[t] = s_total
        k_factor_series[t] = k_val
        f_hl_series[t] = f_hl_val
        i_max_pu_series[t] = i_max_pu
        feeder_loss_kw_series[t] = p_feeder
        q_excess_ind_series[t] = q_ex_ind
        q_excess_cap_series[t] = q_ex_cap
        reactive_penalty_series[t] = pen_eur
        feeder_loss_cost_series[t] = feeder_eur
        comp_loss_cost_series[t] = comp_eur
        apf_loss_cost_series[t] = apf_eur

    # Multi-step aggregations (strictly math.fsum)
    active_import_kwh = math.fsum(active_import_terms)
    active_export_kwh = math.fsum(active_export_terms)
    active_net_kwh = math.fsum(p * step_hours for p in p_kw)
    energy_balance_err = abs((active_import_kwh - active_export_kwh) - active_net_kwh)

    reactive_ind_kvarh = math.fsum(reactive_ind_terms)
    reactive_cap_kvarh = math.fsum(reactive_cap_terms)
    q_ex_ind_kvarh = math.fsum(x * step_hours for x in q_excess_ind_series)
    q_ex_cap_kvarh = math.fsum(x * step_hours for x in q_excess_cap_series)
    q_ex_tot_kvarh = q_ex_ind_kvarh + q_ex_cap_kvarh
    apparent_kvah = math.fsum(s * step_hours for s in s_total_series)

    feeder_loss_kwh = math.fsum(x * step_hours for x in feeder_loss_kw_series)
    comp_loss_kwh = math.fsum(x * step_hours for x in comp_loss_kw_series)
    apf_loss_kwh = math.fsum(x * step_hours for x in apf_loss_kw_series)
    total_loss_kwh = math.fsum((feeder_loss_kwh, comp_loss_kwh, apf_loss_kwh))

    peak_s_total = max(s_total_series)
    reactive_penalty_eur = math.fsum(reactive_penalty_series)
    feeder_loss_cost_eur = math.fsum(feeder_loss_cost_series)
    comp_loss_cost_eur = math.fsum(comp_loss_cost_series)
    apf_loss_cost_eur = math.fsum(apf_loss_cost_series)
    demand_charge_eur = peak_s_total * demand_charge_eur_per_kva
    total_cost_eur = math.fsum(
        (
            reactive_penalty_eur,
            feeder_loss_cost_eur,
            comp_loss_cost_eur,
            apf_loss_cost_eur,
            demand_charge_eur,
        )
    )
    step_cost_sum = (
        math.fsum(
            reactive_penalty_series[t]
            + feeder_loss_cost_series[t]
            + comp_loss_cost_series[t]
            + apf_loss_cost_series[t]
            for t in range(n)
        )
        + demand_charge_eur
    )
    cost_sum_err = abs(total_cost_eur - step_cost_sum)

    # Per-order peak & p95 IHD
    ihd_i_peak: dict[int, float] = {}
    ihd_i_p95: dict[int, float] = {}
    ihd_v_peak: dict[int, float] = {}
    ihd_v_p95: dict[int, float] = {}
    viol_i_peak: list[int] = []
    viol_i_p95: list[int] = []
    viol_v_peak: list[int] = []
    viol_v_p95: list[int] = []

    for j, h in enumerate(orders):
        i_peak_h = max(ihd_i_series_by_order[j])
        i_p95_h = _percentile(ihd_i_series_by_order[j], 95.0)
        v_peak_h = max(ihd_v_series_by_order[j])
        v_p95_h = _percentile(ihd_v_series_by_order[j], 95.0)
        ihd_i_peak[h] = i_peak_h
        ihd_i_p95[h] = i_p95_h
        ihd_v_peak[h] = v_peak_h
        ihd_v_p95[h] = v_p95_h

        lim_i = ihd_i_limit_tuple[j]
        if i_peak_h > lim_i + _tol(lim_i):
            viol_i_peak.append(h)
        if i_p95_h > lim_i + _tol(lim_i):
            viol_i_p95.append(h)
        if v_peak_h > ihd_v_lim + _tol(ihd_v_lim):
            viol_v_peak.append(h)
        if v_p95_h > ihd_v_lim + _tol(ihd_v_lim):
            viol_v_p95.append(h)

    peak_thd_v = max(thd_v_series)
    p95_thd_v = _percentile(thd_v_series, 95.0)
    peak_tdd = max(tdd_series)
    p95_tdd = _percentile(tdd_series, 95.0)

    v_thd_p95_ok = p95_thd_v <= thd_v_lim + _tol(thd_v_lim)
    v_thd_peak_ok = peak_thd_v <= thd_v_lim + _tol(thd_v_lim)
    v_ihd_p95_ok = len(viol_v_p95) == 0
    v_ihd_peak_ok = len(viol_v_peak) == 0
    v_p95_ok = v_thd_p95_ok and v_ihd_p95_ok
    v_peak_ok = v_thd_peak_ok and v_ihd_peak_ok

    i_tdd_p95_ok = p95_tdd <= tdd_lim + _tol(tdd_lim)
    i_tdd_peak_ok = peak_tdd <= tdd_lim + _tol(tdd_lim)
    i_ihd_p95_ok = len(viol_i_p95) == 0
    i_ihd_peak_ok = len(viol_i_peak) == 0
    i_p95_ok = i_tdd_p95_ok and i_ihd_p95_ok
    i_peak_ok = i_tdd_peak_ok and i_ihd_peak_ok

    peak_k = max(k_factor_series)
    p95_k = _percentile(k_factor_series, 95.0)
    mean_k = math.fsum(k_factor_series) / n
    peak_f_hl = max(f_hl_series)
    p95_f_hl = _percentile(f_hl_series, 95.0)
    min_i_max = min(i_max_pu_series)
    overload_kvah = math.fsum(x * step_hours for x in overload_kva_series)

    summary: dict[str, Any] = {
        "energy": {
            "active_import_kwh": active_import_kwh,
            "active_export_kwh": active_export_kwh,
            "active_net_kwh": active_net_kwh,
            "reactive_inductive_kvarh": reactive_ind_kvarh,
            "reactive_capacitive_kvarh": reactive_cap_kvarh,
            "reactive_excess_inductive_kvarh": q_ex_ind_kvarh,
            "reactive_excess_capacitive_kvarh": q_ex_cap_kvarh,
            "reactive_excess_total_kvarh": q_ex_tot_kvarh,
            "apparent_kvah": apparent_kvah,
            "feeder_loss_kwh": feeder_loss_kwh,
            "comp_loss_kwh": comp_loss_kwh,
            "apf_loss_kwh": apf_loss_kwh,
            "total_loss_kwh": total_loss_kwh,
        },
        "power_quality": {
            "peak_i_fundamental_a": max(i1_series),
            "peak_i_rms_a": max(i_rms_series),
            "mean_i_rms_a": math.fsum(i_rms_series) / n,
            "peak_thd_i_pct": max(thd_i_series),
            "p95_thd_i_pct": _percentile(thd_i_series, 95.0),
            "peak_tdd_pct": peak_tdd,
            "p95_tdd_pct": p95_tdd,
            "peak_thd_v_pct": peak_thd_v,
            "p95_thd_v_pct": p95_thd_v,
            "peak_max_ihd_v_pct": max(max_ihd_v_series),
            "p95_max_ihd_v_pct": _percentile(max_ihd_v_series, 95.0),
            "ihd_i_peak_pct": ihd_i_peak,
            "ihd_i_p95_pct": ihd_i_p95,
            "ihd_v_peak_pct": ihd_v_peak,
            "ihd_v_p95_pct": ihd_v_p95,
            "min_displacement_pf": min(disp_pf_series),
            "mean_displacement_pf": math.fsum(disp_pf_series) / n,
            "min_true_pf": min(true_pf_series),
            "mean_true_pf": math.fsum(true_pf_series) / n,
            "peak_distortion_kva": max(d_kva_series),
            "peak_s_total_kva": peak_s_total,
            "peak_p_kw": max(abs(p) for p in p_kw),
            "peak_abs_q_kvar": max(abs(q) for q in q_kvar),
        },
        "compliance": {
            "voltage_thd_p95_compliant": v_thd_p95_ok,
            "voltage_thd_peak_compliant": v_thd_peak_ok,
            "voltage_ihd_p95_compliant": v_ihd_p95_ok,
            "voltage_ihd_peak_compliant": v_ihd_peak_ok,
            "voltage_p95_compliant": v_p95_ok,
            "voltage_peak_compliant": v_peak_ok,
            "current_tdd_p95_compliant": i_tdd_p95_ok,
            "current_tdd_peak_compliant": i_tdd_peak_ok,
            "current_ihd_p95_compliant": i_ihd_p95_ok,
            "current_ihd_peak_compliant": i_ihd_peak_ok,
            "current_p95_compliant": i_p95_ok,
            "current_peak_compliant": i_peak_ok,
            "ieee519_p95_compliant": v_p95_ok and i_p95_ok,
            "ieee519_peak_compliant": v_peak_ok and i_peak_ok,
            "voltage_thd_violation_steps": v_thd_viol_steps,
            "voltage_ihd_violation_steps": v_ihd_viol_steps,
            "current_tdd_violation_steps": i_tdd_viol_steps,
            "current_ihd_violation_steps": i_ihd_viol_steps,
            "any_ieee519_violation_steps": any_viol_steps,
            "violating_current_orders_peak": viol_i_peak,
            "violating_current_orders_p95": viol_i_p95,
            "violating_voltage_orders_peak": viol_v_peak,
            "violating_voltage_orders_p95": viol_v_p95,
        },
        "transformer": {
            "rated_kva": transformer_rated_kva,
            "pec_r": pec_r,
            "peak_k_factor": peak_k,
            "p95_k_factor": p95_k,
            "mean_k_factor": mean_k,
            "peak_f_hl": peak_f_hl,
            "p95_f_hl": p95_f_hl,
            "peak_eddy_loss_multiplier": 1.0 + peak_f_hl * pec_r,
            "min_i_max_pu": min_i_max,
            "min_derated_kva": (
                min(s_derated_series) if transformer_rated_kva is not None else None
            ),
            "peak_loading_rated_pu": (
                peak_loading_rated if transformer_rated_kva is not None else None
            ),
            "peak_loading_derated_pu": (
                peak_loading_derated if transformer_rated_kva is not None else None
            ),
            "overload_steps": overload_steps,
            "overload_kvah": overload_kvah,
        },
        "costs": {
            "reactive_penalty_eur": reactive_penalty_eur,
            "feeder_loss_cost_eur": feeder_loss_cost_eur,
            "comp_loss_cost_eur": comp_loss_cost_eur,
            "apf_loss_cost_eur": apf_loss_cost_eur,
            "apparent_demand_charge_eur": demand_charge_eur,
            "total_cost_eur": total_cost_eur,
        },
    }

    ts: dict[str, Any] = {
        "q_kvar": list(q_kvar),
        "i_fundamental_a": i1_series,
        "i_rms_a": i_rms_series,
        "thd_i_pct": thd_i_series,
        "tdd_pct": tdd_series,
        "thd_v_pct": thd_v_series,
        "displacement_pf": disp_pf_series,
        "true_pf": true_pf_series,
        "distortion_kva": d_kva_series,
        "s_total_kva": s_total_series,
        "k_factor": k_factor_series,
        "f_hl": f_hl_series,
        "i_max_pu": i_max_pu_series,
        "feeder_loss_kw": feeder_loss_kw_series,
        "reactive_excess_inductive_kvar": q_excess_ind_series,
        "reactive_excess_capacitive_kvar": q_excess_cap_series,
    }
    if transformer_rated_kva is not None:
        ts["s_derated_kva"] = s_derated_series

    recon = {
        "apparent_power_max_err_kva": max_s_err,
        "energy_balance_err_kwh": energy_balance_err,
        "cost_sum_err_eur": cost_sum_err,
    }
    return summary, ts, recon


# ---------------------------------------------------------------------------
# Public simulation & compensation optimization entry point
# ---------------------------------------------------------------------------
def calculate_power_quality_harmonics(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate IEEE 519-2022 power quality, IEEE C57.110 K-factor derating,
    DSO tan(phi) penalties, and optimal reactive + APF compensation.

    Args:
        params: Input configuration dict containing:
            - ``p_kw`` (list[float]): 3-phase fundamental active power per step (kW).
            - ``q_kvar`` (list[float]): 3-phase fundamental reactive power per step (kvar).
            - ``v_ll_kv`` (float): Nominal line-to-line RMS voltage at PCC (kV, > 0).
            - ``s_sc_mva`` (float, optional): PCC short-circuit capacity (MVA, > 0).
            - ``i_sc_a`` (float, optional): PCC short-circuit current (A, > 0).
            - ``x_over_r`` (float, default 5.0): PCC short-circuit X/R ratio (>= 0).
            - ``step_hours`` (float, default 1.0): Timestep duration (hours, > 0).
            - ``i_demand_a`` (float, optional): IEEE 519 maximum demand load current I_L (A).
            - ``feeder_resistance_ohm`` (float, optional): Phase resistance for I^2*R losses (Ohm).
            - ``harmonic_spectrum_ratios`` (dict[int, float], optional): Static I_h / I_1 ratios (h >= 2).
            - ``harmonic_currents_a`` (dict[int, list[float]], optional): Per-step I_h series (A, h >= 2).
            - ``transformer_rated_kva`` (float, optional): Transformer nameplate rating (kVA, > 0).
            - ``transformer_pec_r`` (float, default 0.15): Rated eddy-current loss factor P_EC_R (>= 0).
            - ``tan_phi_inductive_limit`` (float, default 0.33): Inductive tan(phi) threshold (>= 0).
            - ``tan_phi_capacitive_limit`` (float, default 0.0): Capacitive tan(phi) threshold (>= 0).
            - ``reactive_penalty_eur_per_kvarh`` (float, default 0.0): Inductive excess rate (EUR/kvarh).
            - ``capacitive_penalty_eur_per_kvarh`` (float, optional): Capacitive excess rate (EUR/kvarh).
            - ``energy_price_eur_per_kwh`` (float | list[float], default 0.0): Energy price (EUR/kWh).
            - ``apparent_demand_charge_eur_per_kva`` (float, default 0.0): Peak S demand charge (EUR/kVA).
            - ``cap_step_kvar`` (float, default 0.0): Capacitor bank step size (kvar, >= 0).
            - ``cap_num_steps`` (int, default 0): Number of switched capacitor steps (>= 0).
            - ``statcom_max_kvar`` (float, default 0.0): 4-quadrant STATCOM rating (kvar, >= 0).
            - ``loss_kw_per_kvar`` (float, default 0.0): Default reactive comp parasitic loss (kW/kvar).
            - ``cap_loss_kw_per_kvar`` (float, optional): Capacitor bank parasitic loss (kW/kvar).
            - ``statcom_loss_kw_per_kvar`` (float, optional): STATCOM parasitic loss (kW/kvar).
            - ``apf_max_current_a`` (float, default 0.0): APF RMS current capacity (A, >= 0).
            - ``apf_efficiency`` (float, default 0.95): APF cancellation efficiency in (0, 1].
            - ``apf_loss_factor`` (float, default 0.0): APF loss factor (kW per kVA filtered).
            - ``apf_mode`` (str, default "proportional"): "proportional" or "k_factor_priority".
            - ``apf_cost_gated`` (bool, default False): Gate APF per-step on cost non-increase.
            - ``include_timeseries`` (bool, default True): Include per-step timeseries in output.

    Returns:
        Dict with ``network``, ``limits``, ``baseline``, ``compensated``, ``mitigation``,
        ``delta``, ``reconciliation``, and ``timeseries`` (or None).
    """
    if not isinstance(params, dict):
        raise ValueError(f"params must be a dict, got {type(params).__name__}")
    if "p_kw" not in params or "q_kvar" not in params or "v_ll_kv" not in params:
        raise ValueError("params must include 'p_kw', 'q_kvar', and 'v_ll_kv'")

    p_kw = _require_float_series(params["p_kw"], "p_kw", allow_negative=True)
    n = len(p_kw)
    q_kvar = _require_float_series(
        params["q_kvar"], "q_kvar", expected_len=n, allow_negative=True
    )
    v_ll_kv = _require_finite_float(params["v_ll_kv"], "v_ll_kv", allow_zero=False)
    v_ll_v = v_ll_kv * 1000.0
    v_ln_v = v_ll_v / _SQRT3
    sqrt3_v_ll = _SQRT3 * v_ll_kv

    # Short-circuit parameters
    raw_s_sc = params.get("s_sc_mva")
    raw_i_sc = params.get("i_sc_a")
    if raw_s_sc is None and raw_i_sc is None:
        raise ValueError("Either 's_sc_mva' or 'i_sc_a' must be provided")
    if raw_s_sc is not None and raw_i_sc is not None:
        s_sc_mva = _require_finite_float(raw_s_sc, "s_sc_mva", allow_zero=False)
        i_sc_a = _require_finite_float(raw_i_sc, "i_sc_a", allow_zero=False)
        expected_i_sc = (s_sc_mva * 1000.0) / sqrt3_v_ll
        if abs(expected_i_sc - i_sc_a) > max(1e-6, 1e-4 * max(expected_i_sc, i_sc_a)):
            raise ValueError(
                f"s_sc_mva ({s_sc_mva}) and i_sc_a ({i_sc_a}) are inconsistent for v_ll_kv={v_ll_kv}"
            )
    elif raw_s_sc is not None:
        s_sc_mva = _require_finite_float(raw_s_sc, "s_sc_mva", allow_zero=False)
        i_sc_a = (s_sc_mva * 1000.0) / sqrt3_v_ll
    else:
        i_sc_a = _require_finite_float(raw_i_sc, "i_sc_a", allow_zero=False)
        s_sc_mva = (sqrt3_v_ll * i_sc_a) / 1000.0

    x_over_r = _require_finite_float(
        params.get("x_over_r", _DEFAULT_X_OVER_R), "x_over_r"
    )
    step_hours = _require_finite_float(
        params.get("step_hours", _DEFAULT_STEP_HOURS), "step_hours", allow_zero=False
    )

    z_s_ohm = v_ln_v / i_sc_a
    r_s_ohm = z_s_ohm / math.sqrt(1.0 + x_over_r * x_over_r)
    x_s_ohm = r_s_ohm * x_over_r
    raw_r_feeder = params.get("feeder_resistance_ohm")
    r_feeder_ohm = (
        _require_finite_float(raw_r_feeder, "feeder_resistance_ohm")
        if raw_r_feeder is not None
        else r_s_ohm
    )

    # Harmonics validation
    raw_ratios = params.get("harmonic_spectrum_ratios")
    raw_currents = params.get("harmonic_currents_a")
    if raw_ratios is not None and raw_currents is not None:
        raise ValueError(
            "Provide at most one of 'harmonic_spectrum_ratios' or 'harmonic_currents_a'"
        )

    i1_base = [math.hypot(p_kw[t], q_kvar[t]) / sqrt3_v_ll for t in range(n)]
    orders_list: list[int] = []
    harm_base_by_order: list[list[float]] = []

    if raw_ratios is not None:
        if not isinstance(raw_ratios, dict):
            raise ValueError("harmonic_spectrum_ratios must be a dict[int, float]")
        for raw_h, raw_r in sorted(raw_ratios.items()):
            h = _require_strict_int(raw_h, "harmonic order", min_value=2)
            ratio = _require_finite_float(raw_r, f"harmonic_spectrum_ratios[{h}]")
            orders_list.append(h)
            harm_base_by_order.append([ratio * i1_t for i1_t in i1_base])
    elif raw_currents is not None:
        if not isinstance(raw_currents, dict):
            raise ValueError("harmonic_currents_a must be a dict[int, list[float]]")
        for raw_h, raw_series in sorted(raw_currents.items()):
            h = _require_strict_int(raw_h, "harmonic order", min_value=2)
            series = _require_float_series(
                raw_series,
                f"harmonic_currents_a[{h}]",
                expected_len=n,
                allow_negative=False,
            )
            orders_list.append(h)
            harm_base_by_order.append(series)

    orders = tuple(orders_list)
    m = len(orders)

    # Demand current I_L
    raw_i_demand = params.get("i_demand_a")
    any_nonzero_harm = any(any(val > 0.0 for val in s) for s in harm_base_by_order)
    if raw_i_demand is not None:
        i_demand_a = _require_finite_float(raw_i_demand, "i_demand_a", allow_zero=False)
    else:
        peak_i1 = max(i1_base)
        if peak_i1 > 0.0:
            i_demand_a = peak_i1
        elif any_nonzero_harm:
            raise ValueError(
                "i_demand_a must be provided when peak fundamental current is zero "
                "and harmonic currents are non-zero"
            )
        else:
            i_demand_a = 0.0

    # Transformer parameters
    raw_tx_kva = params.get("transformer_rated_kva")
    tx_rated_kva = (
        _require_finite_float(raw_tx_kva, "transformer_rated_kva", allow_zero=False)
        if raw_tx_kva is not None
        else None
    )
    tx_pec_r = _require_finite_float(
        params.get("transformer_pec_r", _DEFAULT_TRANSFORMER_PEC_R), "transformer_pec_r"
    )

    # Tariffs & energy prices
    tan_phi_ind = _require_finite_float(
        params.get("tan_phi_inductive_limit", _DEFAULT_TAN_PHI_INDUCTIVE_LIMIT),
        "tan_phi_inductive_limit",
    )
    tan_phi_cap = _require_finite_float(
        params.get("tan_phi_capacitive_limit", _DEFAULT_TAN_PHI_CAPACITIVE_LIMIT),
        "tan_phi_capacitive_limit",
    )
    pen_ind_rate = _require_finite_float(
        params.get("reactive_penalty_eur_per_kvarh", 0.0),
        "reactive_penalty_eur_per_kvarh",
    )
    raw_cap_pen = params.get("capacitive_penalty_eur_per_kvarh")
    pen_cap_rate = (
        _require_finite_float(raw_cap_pen, "capacitive_penalty_eur_per_kvarh")
        if raw_cap_pen is not None
        else pen_ind_rate
    )
    raw_e_price = params.get("energy_price_eur_per_kwh", 0.0)
    if isinstance(raw_e_price, (list, tuple)):
        energy_prices = _require_float_series(
            raw_e_price,
            "energy_price_eur_per_kwh",
            expected_len=n,
            allow_negative=False,
        )
    else:
        scalar_price = _require_finite_float(raw_e_price, "energy_price_eur_per_kwh")
        energy_prices = [scalar_price] * n

    demand_charge = _require_finite_float(
        params.get("apparent_demand_charge_eur_per_kva", 0.0),
        "apparent_demand_charge_eur_per_kva",
    )

    # Mitigation parameters
    cap_step_kvar = _require_finite_float(
        params.get("cap_step_kvar", 0.0), "cap_step_kvar"
    )
    cap_num_steps = _require_strict_int(params.get("cap_num_steps", 0), "cap_num_steps")
    statcom_max_kvar = _require_finite_float(
        params.get("statcom_max_kvar", 0.0), "statcom_max_kvar"
    )
    default_loss_per_kvar = _require_finite_float(
        params.get("loss_kw_per_kvar", 0.0), "loss_kw_per_kvar"
    )
    raw_cap_loss = params.get("cap_loss_kw_per_kvar")
    cap_loss_per_kvar = (
        _require_finite_float(raw_cap_loss, "cap_loss_kw_per_kvar")
        if raw_cap_loss is not None
        else default_loss_per_kvar
    )
    raw_stat_loss = params.get("statcom_loss_kw_per_kvar")
    stat_loss_per_kvar = (
        _require_finite_float(raw_stat_loss, "statcom_loss_kw_per_kvar")
        if raw_stat_loss is not None
        else default_loss_per_kvar
    )

    apf_max_current_a = _require_finite_float(
        params.get("apf_max_current_a", 0.0), "apf_max_current_a"
    )
    apf_efficiency = _require_finite_float(
        params.get("apf_efficiency", _DEFAULT_APF_EFFICIENCY),
        "apf_efficiency",
        allow_zero=False,
    )
    if apf_efficiency > 1.0:
        raise ValueError(f"apf_efficiency must be in (0, 1], got {apf_efficiency}")
    apf_loss_factor = _require_finite_float(
        params.get("apf_loss_factor", 0.0), "apf_loss_factor"
    )
    raw_apf_mode = params.get("apf_mode", _DEFAULT_APF_MODE)
    if not isinstance(raw_apf_mode, str) or raw_apf_mode not in _VALID_APF_MODES:
        raise ValueError(
            f"apf_mode must be one of {sorted(_VALID_APF_MODES)}, got {raw_apf_mode!r}"
        )
    apf_mode = raw_apf_mode
    apf_cost_gated = _require_bool(
        params.get("apf_cost_gated", False), "apf_cost_gated"
    )
    include_timeseries = _require_bool(
        params.get("include_timeseries", True), "include_timeseries"
    )

    # IEEE 519-2022 limits
    voltage_limits = ieee519_voltage_limits(v_ll_kv)
    isc_over_il: float | None = (i_sc_a / i_demand_a) if i_demand_a > 0.0 else None
    current_limits = ieee519_current_limits(
        isc_over_il if isc_over_il is not None else 1000.0,
        v_ll_kv=v_ll_kv,
    )
    ihd_i_limits_dict: dict[int, float] = {
        h: ieee519_order_current_limit_pct(h, current_limits) for h in orders
    }
    ihd_i_limit_tuple = tuple(ihd_i_limits_dict[h] for h in orders)
    z_h_ohms = tuple(math.hypot(r_s_ohm, h * x_s_ohm) for h in orders)
    h_sq_tuple = tuple(h * h for h in orders)

    # 1. Baseline evaluation
    zero_series = [0.0] * n
    baseline_summary, baseline_ts, base_recon = _evaluate_scenario(
        p_kw=p_kw,
        q_kvar=q_kvar,
        harm_by_order=harm_base_by_order,
        orders=orders,
        z_h_ohms=z_h_ohms,
        h_sq_tuple=h_sq_tuple,
        v_ll_kv=v_ll_kv,
        v_ln_v=v_ln_v,
        i_demand_a=i_demand_a,
        r_feeder_ohm=r_feeder_ohm,
        step_hours=step_hours,
        tan_phi_ind=tan_phi_ind,
        tan_phi_cap=tan_phi_cap,
        pen_ind_rate=pen_ind_rate,
        pen_cap_rate=pen_cap_rate,
        energy_prices=energy_prices,
        demand_charge_eur_per_kva=demand_charge,
        voltage_limits=voltage_limits,
        current_limits=current_limits,
        ihd_i_limit_tuple=ihd_i_limit_tuple,
        transformer_rated_kva=tx_rated_kva,
        transformer_pec_r=tx_pec_r,
        comp_loss_kw_series=zero_series,
        apf_loss_kw_series=zero_series,
    )

    # 2. APF harmonic mitigation pass
    apf_active = apf_max_current_a > 0.0 and m > 0
    harm_comp_by_order: list[list[float]] = [list(s) for s in harm_base_by_order]
    apf_current_series: list[float] = [0.0] * n
    apf_loss_kw_series: list[float] = [0.0] * n
    apf_saturation_steps = 0
    apf_max_violation = 0.0
    feeder_coeff_kw = 3.0 * r_feeder_ohm / 1000.0

    if apf_active:
        for t in range(n):
            step_ihs = [harm_base_by_order[j][t] for j in range(m)]
            comp_ihs, i_apf, sat = _apply_apf_step(
                step_ihs, orders, apf_max_current_a, apf_efficiency, apf_mode
            )
            if i_apf > 0.0:
                p_apf_loss = apf_loss_factor * sqrt3_v_ll * i_apf
                if apf_cost_gated:
                    # Engage APF only if feeder harmonic loss savings >= APF parasitic loss
                    base_ih_sq = math.fsum(ih * ih for ih in step_ihs)
                    comp_ih_sq = math.fsum(ih * ih for ih in comp_ihs)
                    saved_feeder_kw = feeder_coeff_kw * (base_ih_sq - comp_ih_sq)
                    if p_apf_loss > saved_feeder_kw + _tol(max(1.0, saved_feeder_kw)):
                        comp_ihs = step_ihs
                        i_apf = 0.0
                        sat = False
                        p_apf_loss = 0.0
                for j in range(m):
                    harm_comp_by_order[j][t] = comp_ihs[j]
                apf_current_series[t] = i_apf
                apf_loss_kw_series[t] = p_apf_loss
                if sat:
                    apf_saturation_steps += 1
                viol = max(0.0, i_apf - apf_max_current_a)
                if viol > apf_max_violation:
                    apf_max_violation = viol

    # Precompute post-APF distortion power squared for reactive dispatch
    d_comp_sq: list[float] = [0.0] * n
    if m > 0:
        three_v_ll_sq = 3.0 * v_ll_kv * v_ll_kv
        for t in range(n):
            ih_sq_t = math.fsum(
                harm_comp_by_order[j][t] * harm_comp_by_order[j][t] for j in range(m)
            )
            d_comp_sq[t] = three_v_ll_sq * ih_sq_t

    # 3. Reactive compensation pass (Switched Capacitor Bank + STATCOM)
    reactive_active = (
        cap_num_steps > 0 and cap_step_kvar > 0.0
    ) or statcom_max_kvar > 0.0
    cap_steps_series: list[int] = [0] * n
    q_statcom_series: list[float] = [0.0] * n
    q_comp_net_series: list[float] = list(q_kvar)
    comp_loss_kw_series: list[float] = [0.0] * n

    if reactive_active:
        q_feeder_coeff = r_feeder_ohm / (1000.0 * v_ll_kv * v_ll_kv)
        r_ind = pen_ind_rate * step_hours
        r_cap = pen_cap_rate * step_hours

        unconstrained_costs: list[float] = [0.0] * n
        unconstrained_s: list[float] = [0.0] * n
        s_min_achievable: list[float] = [0.0] * n

        for t in range(n):
            pt = p_kw[t]
            qt = q_kvar[t]
            abs_pt = abs(pt)
            e_dt = energy_prices[t] * step_hours
            a_quad = q_feeder_coeff * e_dt
            b_cap = cap_loss_per_kvar * e_dt
            b_stat = stat_loss_per_kvar * e_dt
            q_ind_lim = abs_pt * tan_phi_ind
            q_cap_lim = abs_pt * tan_phi_cap

            _, c_opt, k_opt, q_net_opt, q_stat_opt = _solve_step_reactive(
                qt,
                cap_step_kvar,
                cap_num_steps,
                statcom_max_kvar,
                q_ind_lim,
                q_cap_lim,
                a_quad,
                r_ind,
                r_cap,
                b_cap,
                b_stat,
            )
            cap_steps_series[t] = k_opt
            q_statcom_series[t] = q_stat_opt
            q_comp_net_series[t] = q_net_opt
            comp_loss_kw_series[t] = (k_opt * cap_step_kvar) * cap_loss_per_kvar + abs(
                q_stat_opt
            ) * stat_loss_per_kvar
            unconstrained_costs[t] = c_opt
            unconstrained_s[t] = math.sqrt(
                pt * pt + q_net_opt * q_net_opt + d_comp_sq[t]
            )
            if demand_charge > 0.0:
                q_min_abs = _min_abs_q_achievable(
                    qt, cap_step_kvar, cap_num_steps, statcom_max_kvar
                )
                s_min_achievable[t] = math.sqrt(
                    pt * pt + q_min_abs * q_min_abs + d_comp_sq[t]
                )

        # Optional horizon-wide peak apparent-power demand shaving pass
        if demand_charge > 0.0:
            s_floor = max(s_min_achievable)
            s_ceil = max(unconstrained_s)
            if s_ceil > s_floor + _tol(s_ceil):
                base_u_cost = math.fsum(unconstrained_costs)
                peak_indices = [
                    t for t in range(n) if unconstrained_s[t] > s_floor + _tol(s_floor)
                ]

                def eval_s_cap(s_cap: float) -> float:
                    extra_terms: list[float] = []
                    for t in peak_indices:
                        if unconstrained_s[t] <= s_cap + _tol(s_cap):
                            continue
                        pt = p_kw[t]
                        rem_sq = s_cap * s_cap - pt * pt - d_comp_sq[t]
                        if rem_sq < -_tol(max(1.0, s_cap * s_cap)):
                            return math.inf
                        q_abs_cap = math.sqrt(max(0.0, rem_sq))
                        abs_pt = abs(pt)
                        e_dt = energy_prices[t] * step_hours
                        feas, c_cap, _, _, _ = _solve_step_reactive(
                            q_kvar[t],
                            cap_step_kvar,
                            cap_num_steps,
                            statcom_max_kvar,
                            abs_pt * tan_phi_ind,
                            abs_pt * tan_phi_cap,
                            q_feeder_coeff * e_dt,
                            r_ind,
                            r_cap,
                            cap_loss_per_kvar * e_dt,
                            stat_loss_per_kvar * e_dt,
                            q_abs_cap=q_abs_cap,
                        )
                        if not feas:
                            return math.inf
                        extra_terms.append(c_cap - unconstrained_costs[t])
                    return base_u_cost + math.fsum(extra_terms) + demand_charge * s_cap

                # Coarse grid + golden-section refinement on [s_floor, s_ceil]
                s_base_peak = float(
                    baseline_summary["power_quality"]["peak_s_total_kva"]
                )
                grid_points = [
                    s_floor + (s_ceil - s_floor) * (idx / 8.0) for idx in range(9)
                ]
                if s_floor < s_base_peak < s_ceil:
                    grid_points.append(s_base_peak)
                grid_points.sort()

                best_s_cap = s_ceil
                best_obj = eval_s_cap(s_ceil)
                best_idx = len(grid_points) - 1
                for idx, gp in enumerate(grid_points):
                    obj = eval_s_cap(gp)
                    if obj < best_obj - _tol(max(1.0, best_obj)):
                        best_obj = obj
                        best_s_cap = gp
                        best_idx = idx

                lo_g = grid_points[max(0, best_idx - 1)]
                hi_g = grid_points[min(len(grid_points) - 1, best_idx + 1)]
                phi = 0.5 * (math.sqrt(5.0) - 1.0)
                if hi_g > lo_g + _tol(hi_g):
                    x1 = hi_g - phi * (hi_g - lo_g)
                    x2 = lo_g + phi * (hi_g - lo_g)
                    f1 = eval_s_cap(x1)
                    f2 = eval_s_cap(x2)
                    for _ in range(20):
                        if f1 <= f2:
                            hi_g = x2
                            x2 = x1
                            f2 = f1
                            x1 = hi_g - phi * (hi_g - lo_g)
                            f1 = eval_s_cap(x1)
                        else:
                            lo_g = x1
                            x1 = x2
                            f1 = f2
                            x2 = lo_g + phi * (hi_g - lo_g)
                            f2 = eval_s_cap(x2)
                    for cand_s, cand_f in ((x1, f1), (x2, f2)):
                        if cand_f < best_obj - _tol(max(1.0, best_obj)):
                            best_obj = cand_f
                            best_s_cap = cand_s

                if best_s_cap < s_ceil - _tol(s_ceil):
                    for t in peak_indices:
                        if unconstrained_s[t] <= best_s_cap + _tol(best_s_cap):
                            continue
                        pt = p_kw[t]
                        rem_sq = max(
                            0.0, best_s_cap * best_s_cap - pt * pt - d_comp_sq[t]
                        )
                        q_abs_cap = math.sqrt(rem_sq)
                        abs_pt = abs(pt)
                        e_dt = energy_prices[t] * step_hours
                        feas, _, k_opt, q_net_opt, q_stat_opt = _solve_step_reactive(
                            q_kvar[t],
                            cap_step_kvar,
                            cap_num_steps,
                            statcom_max_kvar,
                            abs_pt * tan_phi_ind,
                            abs_pt * tan_phi_cap,
                            q_feeder_coeff * e_dt,
                            r_ind,
                            r_cap,
                            cap_loss_per_kvar * e_dt,
                            stat_loss_per_kvar * e_dt,
                            q_abs_cap=q_abs_cap,
                        )
                        if feas:
                            cap_steps_series[t] = k_opt
                            q_statcom_series[t] = q_stat_opt
                            q_comp_net_series[t] = q_net_opt
                            comp_loss_kw_series[t] = (
                                k_opt * cap_step_kvar
                            ) * cap_loss_per_kvar + abs(q_stat_opt) * stat_loss_per_kvar

    # 4. Compensated evaluation
    comp_summary, comp_ts, comp_recon = _evaluate_scenario(
        p_kw=p_kw,
        q_kvar=q_comp_net_series,
        harm_by_order=harm_comp_by_order,
        orders=orders,
        z_h_ohms=z_h_ohms,
        h_sq_tuple=h_sq_tuple,
        v_ll_kv=v_ll_kv,
        v_ln_v=v_ln_v,
        i_demand_a=i_demand_a,
        r_feeder_ohm=r_feeder_ohm,
        step_hours=step_hours,
        tan_phi_ind=tan_phi_ind,
        tan_phi_cap=tan_phi_cap,
        pen_ind_rate=pen_ind_rate,
        pen_cap_rate=pen_cap_rate,
        energy_prices=energy_prices,
        demand_charge_eur_per_kva=demand_charge,
        voltage_limits=voltage_limits,
        current_limits=current_limits,
        ihd_i_limit_tuple=ihd_i_limit_tuple,
        transformer_rated_kva=tx_rated_kva,
        transformer_pec_r=tx_pec_r,
        comp_loss_kw_series=comp_loss_kw_series,
        apf_loss_kw_series=apf_loss_kw_series,
    )

    # Reactive power balance reconciliation
    q_bal_max_err = 0.0
    for t in range(n):
        q_reconstructed = (
            q_comp_net_series[t]
            + cap_steps_series[t] * cap_step_kvar
            + q_statcom_series[t]
        )
        err = abs(q_reconstructed - q_kvar[t])
        if err > q_bal_max_err:
            q_bal_max_err = err

    cap_total_kvarh = math.fsum(
        (k * cap_step_kvar) * step_hours for k in cap_steps_series
    )
    statcom_total_abs_kvarh = math.fsum(abs(qs) * step_hours for qs in q_statcom_series)

    mitigation: dict[str, Any] = {
        "cap_step_kvar": cap_step_kvar,
        "cap_num_steps": cap_num_steps,
        "statcom_max_kvar": statcom_max_kvar,
        "apf_max_current_a": apf_max_current_a,
        "apf_efficiency": apf_efficiency,
        "apf_mode": apf_mode,
        "apf_active": apf_active,
        "reactive_active": reactive_active,
        "cap_avg_steps_engaged": math.fsum(float(k) for k in cap_steps_series) / n,
        "cap_max_steps_engaged": max(cap_steps_series),
        "cap_total_kvarh": cap_total_kvarh,
        "statcom_peak_abs_kvar": max(abs(qs) for qs in q_statcom_series),
        "statcom_total_abs_kvarh": statcom_total_abs_kvarh,
        "apf_peak_current_a": max(apf_current_series),
        "apf_mean_current_a": math.fsum(apf_current_series) / n,
        "apf_saturation_steps": apf_saturation_steps,
        "comp_loss_kwh": comp_summary["energy"]["comp_loss_kwh"],
        "apf_loss_kwh": comp_summary["energy"]["apf_loss_kwh"],
        "comp_loss_cost_eur": comp_summary["costs"]["comp_loss_cost_eur"],
        "apf_loss_cost_eur": comp_summary["costs"]["apf_loss_cost_eur"],
    }

    delta: dict[str, Any] = {
        "total_cost_savings_eur": (
            baseline_summary["costs"]["total_cost_eur"]
            - comp_summary["costs"]["total_cost_eur"]
        ),
        "reactive_penalty_savings_eur": (
            baseline_summary["costs"]["reactive_penalty_eur"]
            - comp_summary["costs"]["reactive_penalty_eur"]
        ),
        "feeder_loss_savings_kwh": (
            baseline_summary["energy"]["feeder_loss_kwh"]
            - comp_summary["energy"]["feeder_loss_kwh"]
        ),
        "feeder_loss_cost_savings_eur": (
            baseline_summary["costs"]["feeder_loss_cost_eur"]
            - comp_summary["costs"]["feeder_loss_cost_eur"]
        ),
        "demand_charge_savings_eur": (
            baseline_summary["costs"]["apparent_demand_charge_eur"]
            - comp_summary["costs"]["apparent_demand_charge_eur"]
        ),
        "peak_tdd_reduction_pct": (
            baseline_summary["power_quality"]["peak_tdd_pct"]
            - comp_summary["power_quality"]["peak_tdd_pct"]
        ),
        "p95_tdd_reduction_pct": (
            baseline_summary["power_quality"]["p95_tdd_pct"]
            - comp_summary["power_quality"]["p95_tdd_pct"]
        ),
        "peak_thd_v_reduction_pct": (
            baseline_summary["power_quality"]["peak_thd_v_pct"]
            - comp_summary["power_quality"]["peak_thd_v_pct"]
        ),
        "p95_thd_v_reduction_pct": (
            baseline_summary["power_quality"]["p95_thd_v_pct"]
            - comp_summary["power_quality"]["p95_thd_v_pct"]
        ),
        "peak_k_factor_reduction": (
            baseline_summary["transformer"]["peak_k_factor"]
            - comp_summary["transformer"]["peak_k_factor"]
        ),
        "peak_s_total_reduction_kva": (
            baseline_summary["power_quality"]["peak_s_total_kva"]
            - comp_summary["power_quality"]["peak_s_total_kva"]
        ),
        "transformer_overload_steps_avoided": (
            baseline_summary["transformer"]["overload_steps"]
            - comp_summary["transformer"]["overload_steps"]
        ),
        "ieee519_violation_steps_avoided": (
            baseline_summary["compliance"]["any_ieee519_violation_steps"]
            - comp_summary["compliance"]["any_ieee519_violation_steps"]
        ),
    }

    reconciliation: dict[str, float] = {
        "baseline_apparent_power_max_err_kva": base_recon["apparent_power_max_err_kva"],
        "compensated_apparent_power_max_err_kva": comp_recon[
            "apparent_power_max_err_kva"
        ],
        "baseline_energy_balance_err_kwh": base_recon["energy_balance_err_kwh"],
        "compensated_energy_balance_err_kwh": comp_recon["energy_balance_err_kwh"],
        "reactive_power_balance_max_err_kvar": q_bal_max_err,
        "apf_capacity_max_violation_a": apf_max_violation,
        "baseline_cost_sum_err_eur": base_recon["cost_sum_err_eur"],
        "compensated_cost_sum_err_eur": comp_recon["cost_sum_err_eur"],
    }

    timeseries: dict[str, Any] | None = None
    if include_timeseries:
        timeseries = {
            "baseline": baseline_ts,
            "compensated": comp_ts,
            "mitigation": {
                "cap_steps": cap_steps_series,
                "cap_kvar": [k * cap_step_kvar for k in cap_steps_series],
                "statcom_kvar": q_statcom_series,
                "apf_current_a": apf_current_series,
                "comp_loss_kw": comp_loss_kw_series,
                "apf_loss_kw": apf_loss_kw_series,
            },
        }

    return {
        "network": {
            "n_steps": n,
            "step_hours": step_hours,
            "v_ll_kv": v_ll_kv,
            "v_ln_v": v_ln_v,
            "s_sc_mva": s_sc_mva,
            "i_sc_a": i_sc_a,
            "i_demand_a": i_demand_a,
            "isc_over_il": isc_over_il,
            "x_over_r": x_over_r,
            "z_s_ohm": z_s_ohm,
            "r_s_ohm": r_s_ohm,
            "x_s_ohm": x_s_ohm,
            "r_feeder_ohm": r_feeder_ohm,
            "harmonic_orders": list(orders),
        },
        "limits": {
            "voltage": voltage_limits,
            "current": current_limits,
            "ihd_i_limits_pct": ihd_i_limits_dict,
        },
        "baseline": baseline_summary,
        "compensated": comp_summary,
        "mitigation": mitigation,
        "delta": delta,
        "reconciliation": reconciliation,
        "timeseries": timeseries,
    }
