"""Unified multi-standard baseline-delta EMS portfolio KPI synthesis scorecard.

Pure stdlib-only calculation module (dict in / dict out, zero DB/network/I/O
side effects, ``math.fsum`` for all summations — zero bare ``sum()``).

Capabilities:
1. Multi-domain baseline-delta normalization, exact monetary cashflow
   reconciliation, and completeness/provenance coverage scoring across 7 EMS
   pillars:
   - ``electricity_markets`` (energy cost, FaaS/ancillary revenue, imbalance,
     congestion, peak kW, grid import/export, self-consumption/sufficiency,
     LCOE/LCOS)
   - ``heat_multi_carrier`` (thermal demand/cost, solar/HP/CHP heat,
     renewable heat share, LCOH)
   - ``mobility_fleet`` (EV/swap energy, charging cost, V2G revenue, SLA)
   - ``hydrogen_p2x`` (kg H2, revenue, electrolyzer cost, LCOH2, RFNBO %)
   - ``carbon_24_7_cfe`` (Scope 1/2/3 & total tCO2e, 24/7 hourly CFE %,
     carbon cost, GoO revenue, MAC)
   - ``resilience_adequacy`` (LOLE, EENS, VoLL risk cost, islanded autonomy,
     EN 50160 / EN 13201 compliance)
   - ``finance`` (CAPEX, OPEX, operating cost/revenue, salvage value,
     exact NPV, safeguarded Brent/bisection IRR, fractional simple &
     discounted payback, ROI, BCR/PI, levelized cost deltas)
2. Exact financial engine with safeguarded Brent/bisection IRR over the
   bounded unit-interval reciprocal formulation (detecting ``"unique"``,
   ``"multiple_roots"``, ``"no_root"``, and ``"undefined"`` cleanly without
   divergence or overflow).
3. Exact Multi-Criteria Decision Analysis (MCDA) & Pareto frontier ranking:
   - Weighted-Sum (min-max & vector normalization)
   - Exact TOPSIS (positive/negative ideal separation & closeness in ``[0, 1]``)
   - Exact Pareto dominance frontier, dominance matrix, and non-dominated layers
   - One-at-a-Time (OAT) weight sensitivity analysis with rank-reversal detection
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

# ---------------------------------------------------------------------------
# Module-level fallback constants
# ---------------------------------------------------------------------------
_DEFAULT_DISCOUNT_RATE: float = 0.06
_DEFAULT_PROJECT_LIFETIME_YEARS: int = 15
_DEFAULT_OAT_DELTA: float = 0.10
_FLOAT_EPS: float = 2.220446049250313e-16
_TIE_TOL: float = 1e-12
_ROOT_DEDUP_REL_TOL: float = 1e-9
_MAX_ROLLE_DEGREE: int = 80

Polarity = Literal["cost", "benefit", "neutral"]
CashflowRole = Literal["cost_flow", "revenue_flow"] | None
IrrStatus = Literal["unique", "multiple_roots", "no_root", "undefined"]
OatMethod = Literal["topsis", "weighted_sum_minmax", "weighted_sum_vector"]
PerturbationMode = Literal["relative", "additive"]


@dataclass(frozen=True)
class _MetricSpec:
    name: str
    unit: str
    polarity: Polarity
    allow_negative: bool = False
    is_percentage: bool = False
    cashflow_role: CashflowRole = None


# Canonical 7-pillar EMS schema
PILLAR_NAMES: tuple[str, ...] = (
    "electricity_markets",
    "heat_multi_carrier",
    "mobility_fleet",
    "hydrogen_p2x",
    "carbon_24_7_cfe",
    "resilience_adequacy",
    "finance",
)

_PILLAR_SPECS: dict[str, tuple[_MetricSpec, ...]] = {
    "electricity_markets": (
        _MetricSpec(
            "energy_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "faas_ancillary_revenue_eur",
            "EUR/yr",
            "benefit",
            allow_negative=False,
            cashflow_role="revenue_flow",
        ),
        _MetricSpec(
            "imbalance_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "congestion_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec("peak_demand_kw", "kW", "cost", allow_negative=False),
        _MetricSpec("grid_import_kwh", "kWh/yr", "cost", allow_negative=False),
        _MetricSpec("grid_export_kwh", "kWh/yr", "benefit", allow_negative=False),
        _MetricSpec(
            "self_consumption_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
        _MetricSpec(
            "self_sufficiency_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
        _MetricSpec("lcoe_eur_per_mwh", "EUR/MWh", "cost", allow_negative=True),
        _MetricSpec("lcos_eur_per_mwh", "EUR/MWh", "cost", allow_negative=True),
    ),
    "heat_multi_carrier": (
        _MetricSpec("thermal_demand_mwh", "MWh_th/yr", "neutral", allow_negative=False),
        _MetricSpec(
            "thermal_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec("solar_thermal_mwh", "MWh_th/yr", "benefit", allow_negative=False),
        _MetricSpec("heat_pump_heat_mwh", "MWh_th/yr", "benefit", allow_negative=False),
        _MetricSpec("chp_heat_mwh", "MWh_th/yr", "benefit", allow_negative=False),
        _MetricSpec(
            "renewable_heat_share_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
        _MetricSpec("lcoh_eur_per_mwh", "EUR/MWh_th", "cost", allow_negative=True),
    ),
    "mobility_fleet": (
        _MetricSpec("ev_energy_mwh", "MWh/yr", "neutral", allow_negative=False),
        _MetricSpec(
            "battery_swap_energy_mwh", "MWh/yr", "neutral", allow_negative=False
        ),
        _MetricSpec(
            "charging_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "v2g_revenue_eur",
            "EUR/yr",
            "benefit",
            allow_negative=False,
            cashflow_role="revenue_flow",
        ),
        _MetricSpec(
            "sla_fulfillment_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
    ),
    "hydrogen_p2x": (
        _MetricSpec(
            "hydrogen_produced_kg", "kg_H2/yr", "benefit", allow_negative=False
        ),
        _MetricSpec(
            "hydrogen_revenue_eur",
            "EUR/yr",
            "benefit",
            allow_negative=False,
            cashflow_role="revenue_flow",
        ),
        _MetricSpec(
            "electrolyzer_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec("lcoh2_eur_per_kg", "EUR/kg_H2", "cost", allow_negative=True),
        _MetricSpec(
            "rfnbo_compliance_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
    ),
    "carbon_24_7_cfe": (
        _MetricSpec("scope1_tco2e", "tCO2e/yr", "cost", allow_negative=False),
        _MetricSpec("scope2_tco2e", "tCO2e/yr", "cost", allow_negative=False),
        _MetricSpec("scope3_tco2e", "tCO2e/yr", "cost", allow_negative=False),
        _MetricSpec("total_tco2e", "tCO2e/yr", "cost", allow_negative=False),
        _MetricSpec(
            "hourly_cfe_24_7_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
        _MetricSpec(
            "carbon_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "goo_revenue_eur",
            "EUR/yr",
            "benefit",
            allow_negative=False,
            cashflow_role="revenue_flow",
        ),
        _MetricSpec("mac_eur_per_tco2e", "EUR/tCO2e", "cost", allow_negative=True),
    ),
    "resilience_adequacy": (
        _MetricSpec("lole_hours_per_yr", "h/yr", "cost", allow_negative=False),
        _MetricSpec("eens_mwh_per_yr", "MWh/yr", "cost", allow_negative=False),
        _MetricSpec(
            "voll_risk_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=False,
            cashflow_role="cost_flow",
        ),
        _MetricSpec("islanded_autonomy_hours", "h", "benefit", allow_negative=False),
        _MetricSpec(
            "en50160_compliance_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
        _MetricSpec(
            "en13201_compliance_pct",
            "%",
            "benefit",
            allow_negative=False,
            is_percentage=True,
        ),
    ),
    "finance": (
        _MetricSpec("capex_eur", "EUR", "cost", allow_negative=False),
        _MetricSpec(
            "opex_eur_per_yr",
            "EUR/yr",
            "cost",
            allow_negative=False,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "annual_operating_cost_eur",
            "EUR/yr",
            "cost",
            allow_negative=True,
            cashflow_role="cost_flow",
        ),
        _MetricSpec(
            "annual_revenue_eur",
            "EUR/yr",
            "benefit",
            allow_negative=False,
            cashflow_role="revenue_flow",
        ),
        _MetricSpec("salvage_value_eur", "EUR", "benefit", allow_negative=False),
    ),
}

_FINANCE_META_KEYS: frozenset[str] = frozenset(
    {
        "project_lifetime_years",
        "discount_rate",
        "cashflows_eur",
        "annual_escalation_rate",
        "provenance",
    }
)

_DEFAULT_MCDA_CANDIDATES: tuple[tuple[str, float, Literal["benefit", "cost"]], ...] = (
    ("npv_eur", 0.30, "benefit"),
    ("annual_net_savings_eur", 0.20, "benefit"),
    ("abated_tco2e_per_yr", 0.20, "benefit"),
    ("peak_demand_reduction_kw", 0.10, "benefit"),
    ("hourly_cfe_24_7_pct", 0.10, "benefit"),
    ("islanded_autonomy_hours", 0.10, "benefit"),
)


# ---------------------------------------------------------------------------
# Strict Validation & Defensive Copy Helpers
# ---------------------------------------------------------------------------


def _validate_finite_float(value: Any, name: str) -> float:
    """Validate that ``value`` is a finite int/float (explicitly rejecting bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _validate_non_negative_float(value: Any, name: str) -> float:
    result = _validate_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0.0, got {result}")
    return result


def _validate_percentage(value: Any, name: str) -> float:
    result = _validate_finite_float(value, name)
    if result < 0.0 or result > 100.0:
        raise ValueError(f"{name} must be in [0.0, 100.0], got {result}")
    return result


def _validate_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive int, got {type(value).__name__}")
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {value}")
    return value


def _validate_discount_rate(value: Any, name: str = "discount_rate") -> float:
    rate = _validate_finite_float(value, name)
    if rate <= -1.0:
        raise ValueError(f"{name} must be > -1.0, got {rate}")
    return rate


def _validate_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping, got {type(value).__name__}")
    return value


def _validate_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _clone_plain(value: Any) -> Any:
    """Defensively copy nested plain Python containers to ensure immutability."""
    if isinstance(value, Mapping):
        return {str(k): _clone_plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clone_plain(v) for v in value]
    if isinstance(value, tuple):
        return [_clone_plain(v) for v in value]
    return value


def _validate_metric_value(value: Any, spec: _MetricSpec, context: str) -> float:
    label = f"{context}.{spec.name}"
    if spec.is_percentage:
        return _validate_percentage(value, label)
    if spec.allow_negative:
        return _validate_finite_float(value, label)
    return _validate_non_negative_float(value, label)


# ---------------------------------------------------------------------------
# Financial Engine: NPV, Safeguarded Brent/Bisection IRR, Payback, BCR, ROI
# ---------------------------------------------------------------------------


def _safe_fsum(values: Sequence[float], context: str) -> float:
    """Exact ``math.fsum`` converting float64 overflow into ``ValueError``."""
    try:
        total = math.fsum(values)
    except OverflowError as exc:
        raise ValueError(f"{context} overflow: sum exceeds float64 range") from exc
    if not math.isfinite(total):
        raise ValueError(f"{context} overflow: sum exceeds float64 range")
    return total


def _discount_cashflow(
    cf: float, t: int, discount_rate: float, log_base: float
) -> float:
    """Discount a single period cashflow safely without raw overflow/div-by-zero."""
    if cf == 0.0 or t == 0 or discount_rate == 0.0:
        return cf
    log_denom = float(t) * log_base
    if log_denom > 709.0:
        return 0.0
    if log_denom < -709.0:
        raise ValueError(
            "Discounting overflow: discount_rate and horizon exceed float64 range"
        )
    discounted = cf / ((1.0 + discount_rate) ** t)
    if not math.isfinite(discounted):
        raise ValueError(
            "Discounting overflow: discounted cashflow exceeds float64 range"
        )
    return discounted


def _compute_npv(cashflows: Sequence[float], discount_rate: float) -> float:
    """Compute exact Net Present Value via ``math.fsum``."""
    if discount_rate == 0.0:
        return _safe_fsum(cashflows, "NPV")
    log_base = math.log1p(discount_rate)
    terms: list[float] = []
    for t, cf in enumerate(cashflows):
        if cf == 0.0:
            continue
        disc_cf = _discount_cashflow(cf, t, discount_rate, log_base)
        if disc_cf != 0.0:
            terms.append(disc_cf)
    return _safe_fsum(terms, "NPV")


def _eval_poly(coeffs: Sequence[float], u: float) -> float:
    """Evaluate sum_{j=0}^d coeffs[j] * u^j via ``math.fsum`` on u in [0, 1]."""
    terms: list[float] = []
    u_pow = 1.0
    for c in coeffs:
        if c != 0.0:
            terms.append(c * u_pow)
        u_pow *= u
    return math.fsum(terms)


def _count_sign_changes(values: Sequence[float]) -> int:
    """Count sign changes among non-zero entries."""
    prev_sign = 0
    changes = 0
    for v in values:
        if v == 0.0:
            continue
        cur_sign = 1 if v > 0.0 else -1
        if prev_sign != 0 and cur_sign != prev_sign:
            changes += 1
        prev_sign = cur_sign
    return changes


def _brent_root(
    fn: Callable[[float], float],
    a: float,
    b: float,
    fa: float,
    fb: float,
    max_iter: int = 200,
) -> float:
    """Safeguarded Brent's root finder with guaranteed bisection fallback.

    Requires ``fa * fb <= 0.0`` and ``a < b``.
    """
    if fa == 0.0:
        return a
    if fb == 0.0:
        return b

    orig_a = a
    orig_b = b
    c = a
    fc = fa
    d = b - a
    e = d

    for _ in range(max_iter):
        if (fb > 0.0 and fc > 0.0) or (fb < 0.0 and fc < 0.0):
            c = a
            fc = fa
            d = b - a
            e = d

        if abs(fc) < abs(fb):
            a, b, c = b, c, b
            fa, fb, fc = fb, fc, fb

        tol = 0.5 * _FLOAT_EPS * abs(b) + 1e-300
        m = 0.5 * (c - b)
        if abs(m) <= tol or fb == 0.0:
            break

        if abs(e) >= tol and abs(fa) > abs(fb):
            s = fb / fa
            if a == c:
                p = 2.0 * m * s
                q = 1.0 - s
            else:
                q_ratio = fa / fc
                r_ratio = fb / fc
                p = s * (
                    2.0 * m * q_ratio * (q_ratio - r_ratio) - (b - a) * (r_ratio - 1.0)
                )
                q = (q_ratio - 1.0) * (r_ratio - 1.0) * (s - 1.0)
            if p > 0.0:
                q = -q
            p = abs(p)
            min_bound = min(
                3.0 * m * q - abs(tol * q),
                abs(e * q),
            )
            if 2.0 * p < min_bound:
                e = d
                d = p / q
            else:
                d = m
                e = m
        else:
            d = m
            e = m

        a = b
        fa = fb
        if abs(d) > tol:
            b += d
        else:
            b += tol if m > 0.0 else -tol
        fb = fn(b)

    # Pick the best IEEE-754 float64 neighbor within [orig_a, orig_b]
    best_x = b
    best_f = abs(fb)
    for cand in (
        math.nextafter(b, -math.inf),
        math.nextafter(b, math.inf),
    ):
        if orig_a <= cand <= orig_b:
            fcand = abs(fn(cand))
            if fcand < best_f:
                best_x = cand
                best_f = fcand
    return best_x


def _normalize_poly(coeffs: Sequence[float]) -> list[float]:
    """Strip leading/trailing zeros and scale coefficients into [-1, 1]."""
    start = 0
    end = len(coeffs)
    while start < end and coeffs[start] == 0.0:
        start += 1
    while end > start and coeffs[end - 1] == 0.0:
        end -= 1
    trimmed = list(coeffs[start:end])
    if not trimmed:
        return []
    scale = max(abs(c) for c in trimmed)
    if scale == 0.0:
        return []
    return [c / scale for c in trimmed]


def _dedup_sorted_roots(roots: Sequence[float]) -> list[float]:
    if not roots:
        return []
    ordered = sorted(roots)
    deduped: list[float] = [ordered[0]]
    for r in ordered[1:]:
        prev = deduped[-1]
        if abs(r - prev) > _ROOT_DEDUP_REL_TOL * max(1.0, abs(r), abs(prev)):
            deduped.append(r)
    return deduped


def _find_poly_roots_unit_interval(raw_coeffs: Sequence[float]) -> list[float]:
    """Find all distinct real roots of sum_j c_j u^j = 0 strictly inside (0, 1).

    Uses exact closed forms for degrees 1-2, direct [0, 1] bracketing when
    Descartes sign changes == 1, Rolle's theorem recursive isolation up to
    degree ``_MAX_ROLLE_DEGREE``, and dense log+linear bracket scanning above.
    """
    coeffs = _normalize_poly(raw_coeffs)
    degree = len(coeffs) - 1
    if degree <= 0:
        return []

    sign_changes = _count_sign_changes(coeffs)
    if sign_changes == 0:
        return []

    if degree == 1:
        root = -coeffs[0] / coeffs[1]
        return [root] if 0.0 < root < 1.0 else []

    if sign_changes == 1:
        f0 = coeffs[0]
        f1 = math.fsum(coeffs)
        if f0 * f1 < 0.0:
            root = _brent_root(lambda u: _eval_poly(coeffs, u), 0.0, 1.0, f0, f1)
            return [root] if 0.0 < root < 1.0 else []
        return []

    if degree == 2:
        c0, c1, c2 = coeffs[0], coeffs[1], coeffs[2]
        disc = c1 * c1 - 4.0 * c2 * c0
        disc_tol = max(1e-30, 16.0 * _FLOAT_EPS * max(c1 * c1, abs(4.0 * c2 * c0)))
        if disc < -disc_tol:
            return []
        if disc <= disc_tol:
            root = -c1 / (2.0 * c2)
            return [root] if 0.0 < root < 1.0 else []
        sqrt_disc = math.sqrt(disc)
        q = -0.5 * (c1 + math.copysign(sqrt_disc, c1))
        candidates: list[float] = []
        if q != 0.0:
            candidates.append(q / c2)
            candidates.append(c0 / q)
        else:
            candidates.append(-sqrt_disc / (2.0 * c2))
            candidates.append(sqrt_disc / (2.0 * c2))
        return _dedup_sorted_roots([u for u in candidates if 0.0 < u < 1.0])

    if degree <= _MAX_ROLLE_DEGREE:
        deriv = [float(j) * coeffs[j] for j in range(1, degree + 1)]
        crit_points = _find_poly_roots_unit_interval(deriv)
        grid = [0.0, *crit_points, 1.0]
        vals = [_eval_poly(coeffs, u) for u in grid]
        found: list[float] = []

        # Catch exact zeros and multiple roots (even or odd multiplicity >= 2)
        # at interior critical points using an exact per-point float64 evaluation
        # condition bound; since P is strictly monotonic between consecutive
        # critical points, no other root can lie in adjacent intervals.
        multiple_root_indices: set[int] = set()
        for idx in range(1, len(grid) - 1):
            u_mid = grid[idx]
            cond_sum = math.fsum(abs(c) * (u_mid**j) for j, c in enumerate(coeffs))
            eval_tol = max(1e-300, 16.0 * _FLOAT_EPS * cond_sum)
            if abs(vals[idx]) <= eval_tol:
                found.append(u_mid)
                multiple_root_indices.add(idx)

        for idx in range(len(grid) - 1):
            if idx in multiple_root_indices or (idx + 1) in multiple_root_indices:
                continue
            u_lo, u_hi = grid[idx], grid[idx + 1]
            f_lo, f_hi = vals[idx], vals[idx + 1]
            if f_lo * f_hi < 0.0:
                root = _brent_root(
                    lambda u: _eval_poly(coeffs, u), u_lo, u_hi, f_lo, f_hi
                )
                if 0.0 < root < 1.0:
                    found.append(root)
        return _dedup_sorted_roots(found)

    # High-degree fallback (> _MAX_ROLLE_DEGREE): log + linear dense grid
    log_pts = [10.0 ** (-12.0 + 12.0 * k / 400.0) for k in range(400)]
    lin_pts = [k / 1600.0 for k in range(1, 1600)]
    grid = sorted({0.0, *log_pts, *lin_pts, 1.0})
    vals = [_eval_poly(coeffs, u) for u in grid]
    found_hi: list[float] = []
    for idx in range(len(grid) - 1):
        u_lo, u_hi = grid[idx], grid[idx + 1]
        f_lo, f_hi = vals[idx], vals[idx + 1]
        if f_lo == 0.0 and 0.0 < u_lo < 1.0:
            found_hi.append(u_lo)
        elif f_lo * f_hi < 0.0:
            root = _brent_root(lambda u: _eval_poly(coeffs, u), u_lo, u_hi, f_lo, f_hi)
            if 0.0 < root < 1.0:
                found_hi.append(root)
    return _dedup_sorted_roots(found_hi)


def _polish_irr_root(norm_cfs: Sequence[float], rate: float) -> float:
    """Polish candidate IRR directly on ``_compute_npv`` via local Brent bracket."""
    if rate <= -1.0 or not math.isfinite(rate):
        return rate
    try:
        f_mid = _compute_npv(norm_cfs, rate)
    except (ValueError, OverflowError, ZeroDivisionError):
        return rate
    if f_mid == 0.0:
        return rate

    cf_scale = _safe_fsum([abs(c) for c in norm_cfs], "irr_scale")
    step = max(1e-9, abs(rate) * 1e-9)
    lo = max(-1.0 + 1e-15, rate - step)
    hi = rate + step
    if lo < hi:
        try:
            f_lo = _compute_npv(norm_cfs, lo)
            f_hi = _compute_npv(norm_cfs, hi)
        except (ValueError, OverflowError, ZeroDivisionError):
            return rate
        # Only polish genuine simple-root crossings (not float64 noise at flat multiple roots)
        noise_floor = 1e-12 * cf_scale
        if f_lo * f_hi < 0.0 and (abs(f_lo) > noise_floor or abs(f_hi) > noise_floor):
            polished = _brent_root(
                lambda r: _compute_npv(norm_cfs, r), lo, hi, f_lo, f_hi
            )
            try:
                if abs(_compute_npv(norm_cfs, polished)) < abs(f_mid):
                    return polished
            except (ValueError, OverflowError, ZeroDivisionError):
                return rate
    return rate


def _dedup_irr_roots(norm_cfs: Sequence[float], roots: Sequence[float]) -> list[float]:
    """Deduplicate sorted IRR roots, keeping the lowest-|NPV| representative."""
    if not roots:
        return []
    ordered = sorted(roots)
    deduped: list[float] = [ordered[0]]
    for r in ordered[1:]:
        prev = deduped[-1]
        if abs(r - prev) <= _ROOT_DEDUP_REL_TOL * max(1.0, abs(r), abs(prev)):
            try:
                if abs(_compute_npv(norm_cfs, r)) < abs(_compute_npv(norm_cfs, prev)):
                    deduped[-1] = r
            except (ValueError, OverflowError, ZeroDivisionError):
                pass
        else:
            deduped.append(r)
    return deduped


def _solve_irr(
    cashflows: Sequence[float],
) -> tuple[float | None, IrrStatus, list[float], int]:
    """Compute exact safeguarded IRR across all real rates ``r > -1``.

    Returns ``(irr, irr_status, all_roots, sign_changes)``.
    """
    non_zero_count = len([c for c in cashflows if c != 0.0])
    sign_changes = _count_sign_changes(cashflows)

    if len(cashflows) < 2 or non_zero_count == 0:
        return None, "undefined", [], 0

    if sign_changes == 0:
        return None, "no_root", [], 0

    # Normalize cashflows by max(|cf|) so all IRR arithmetic is strictly scale-
    # invariant and immune to float64 summation overflow (even at +/- 1e308).
    max_abs_cf = max(abs(c) for c in cashflows)
    norm_cfs = [c / max_abs_cf for c in cashflows]

    # Strip leading/trailing zeros for reciprocal polynomial formulation:
    # P(x) = sum_{j=0}^d a_j x^j where x = 1 / (1 + r)
    #   x in (0, 1)  <=> r > 0
    #   x == 1       <=> r == 0
    #   y = 1/x in (0, 1) <=> r = y - 1 in (-1, 0), roots of Q(y) = sum a_{d-j} y^j
    norm_p = _normalize_poly(norm_cfs)
    if len(norm_p) < 2:
        return None, "no_root", [], sign_changes

    raw_rates: list[float] = []

    # 1. Check r == 0.0 (x == 1.0) on normalized cashflows
    if abs(_compute_npv(norm_cfs, 0.0)) <= 1e-14:
        raw_rates.append(0.0)

    # 2. Positive IRR roots: r > 0 <=> x in (0, 1)
    for x_root in _find_poly_roots_unit_interval(norm_p):
        r_cand = (1.0 / x_root) - 1.0
        if math.isfinite(r_cand) and r_cand > -1.0:
            raw_rates.append(_polish_irr_root(norm_cfs, r_cand))

    # 3. Negative IRR roots: r in (-1, 0) <=> y = 1 + r in (0, 1)
    norm_q = list(reversed(norm_p))
    for y_root in _find_poly_roots_unit_interval(norm_q):
        r_cand = y_root - 1.0
        if math.isfinite(r_cand) and r_cand > -1.0:
            raw_rates.append(_polish_irr_root(norm_cfs, r_cand))

    # Verify each candidate actually zeros NPV within a tolerance scaled by the
    # evaluation's own magnitude sum_t |cf_t| / (1 + r)^t. Near r -> -1 the
    # discount factors reach 1e10+, so a fixed sum_t |cf_t| scale would reject
    # genuine roots whose residual is pure float64 rounding.
    verified: list[float] = []
    for r in _dedup_irr_roots(norm_cfs, raw_rates):
        if r <= -1.0 or not math.isfinite(r):
            continue
        try:
            log_base = math.log1p(r)
            cond = _safe_fsum(
                [
                    abs(_discount_cashflow(c, t, r, log_base))
                    for t, c in enumerate(norm_cfs)
                ],
                "irr_cond",
            )
            res = abs(_compute_npv(norm_cfs, r))
            if res <= 1e-9 * cond:
                verified.append(r)
        except (ValueError, OverflowError, ZeroDivisionError):
            if r < 0.0 and abs(_eval_poly(norm_q, 1.0 + r)) <= 1e-9:
                verified.append(r)

    roots = _dedup_irr_roots(norm_cfs, verified)
    if len(roots) == 0:
        return None, "no_root", [], sign_changes
    if len(roots) == 1:
        return roots[0], "unique", roots, sign_changes
    return None, "multiple_roots", roots, sign_changes


def _compute_payback(
    cashflows: Sequence[float], discount_rate: float
) -> tuple[float | None, bool]:
    """Compute exact fractional-year payback and whether recovery is sustained.

    Returns ``(payback_years, is_sustained)``. Returns ``(None, False)`` when
    the cumulative discounted cashflow never recovers to ``>= 0``.
    """
    log_base = 0.0 if discount_rate == 0.0 else math.log1p(discount_rate)
    discounted = [
        _discount_cashflow(cf, t, discount_rate, log_base)
        for t, cf in enumerate(cashflows)
    ]

    cumulative: list[float] = []
    for t in range(len(discounted)):
        cumulative.append(_safe_fsum(discounted[: t + 1], "payback"))

    first_neg_idx: int | None = None
    for idx, val in enumerate(cumulative):
        if val < 0.0:
            first_neg_idx = idx
            break

    if first_neg_idx is None:
        return 0.0, True

    disc_scale = max((abs(v) for v in discounted), default=1.0)
    sust_tol = 1e-12 * disc_scale
    for t in range(first_neg_idx + 1, len(cumulative)):
        if cumulative[t] >= 0.0:
            prev_cum = cumulative[t - 1]
            step_cf = discounted[t]
            frac = (-prev_cum) / step_cf if step_cf > 0.0 else 0.0
            payback = float(t - 1) + frac
            sustained = all(c >= -sust_tol for c in cumulative[t:])
            return payback, sustained

    return None, False


def _capital_recovery_factor(discount_rate: float, lifetime_years: int) -> float:
    """Return exact, cancellation-free Capital Recovery Factor (CRF)."""
    if discount_rate == 0.0:
        return 1.0 / float(lifetime_years)
    log_factor = float(lifetime_years) * math.log1p(discount_rate)
    if log_factor > 709.0:
        return discount_rate
    if log_factor < -709.0:
        return 0.0
    denom = math.expm1(log_factor)
    if denom == 0.0:
        return 1.0 / float(lifetime_years)
    return (discount_rate * math.exp(log_factor)) / denom


def evaluate_financial_metrics(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute exact NPV, safeguarded IRR, payback, BCR/PI, and ROI.

    Args:
        payload: Dict containing either:
            - ``cashflows_eur``: Sequence of finite annual cashflows
              ``[CF_0, CF_1, ..., CF_T]`` (EUR), OR
            - ``capex_eur`` (EUR), ``annual_net_savings_eur`` (EUR/yr),
              optional ``project_lifetime_years`` (int >= 1, default 15),
              optional ``salvage_value_eur`` (EUR, default 0.0), and
              optional ``annual_escalation_rate`` (float > -1.0, default 0.0).
            Plus optional ``discount_rate`` (float > -1.0, default 0.06).

    Returns:
        Dict with exact financial KPIs and reconciliation values.
    """
    data = _validate_mapping(payload, "payload")
    discount_rate = _validate_discount_rate(
        data.get("discount_rate", _DEFAULT_DISCOUNT_RATE), "discount_rate"
    )

    if "cashflows_eur" in data and data["cashflows_eur"] is not None:
        raw_cfs = data["cashflows_eur"]
        if not isinstance(raw_cfs, Sequence) or isinstance(raw_cfs, (str, bytes)):
            raise ValueError("cashflows_eur must be a sequence of finite numbers")
        if len(raw_cfs) == 0:
            raise ValueError("cashflows_eur must contain at least one period")
        cashflows = [
            _validate_finite_float(c, f"cashflows_eur[{idx}]")
            for idx, c in enumerate(raw_cfs)
        ]
        lifetime_years = max(1, len(cashflows) - 1)
    else:
        capex = _validate_finite_float(data.get("capex_eur", 0.0), "capex_eur")
        annual_savings = _validate_finite_float(
            data.get("annual_net_savings_eur", 0.0), "annual_net_savings_eur"
        )
        lifetime_years = _validate_positive_int(
            data.get("project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS),
            "project_lifetime_years",
        )
        salvage = _validate_finite_float(
            data.get("salvage_value_eur", 0.0), "salvage_value_eur"
        )
        escalation = _validate_discount_rate(
            data.get("annual_escalation_rate", 0.0), "annual_escalation_rate"
        )
        cashflows = [-capex]
        log_esc = 0.0 if escalation == 0.0 else math.log1p(escalation)
        for year in range(1, lifetime_years + 1):
            if annual_savings == 0.0:
                cf_t = 0.0
            elif escalation == 0.0 or year == 1:
                cf_t = annual_savings
            else:
                log_scale = float(year - 1) * log_esc
                if log_scale < -709.0:
                    cf_t = 0.0
                elif log_scale > 709.0:
                    raise ValueError(
                        "Escalation overflow: annual_escalation_rate and "
                        "project_lifetime_years exceed float64 range"
                    )
                else:
                    cf_t = annual_savings * ((1.0 + escalation) ** (year - 1))
                    if not math.isfinite(cf_t):
                        raise ValueError(
                            "Escalation overflow: escalated cashflow exceeds "
                            "float64 range"
                        )
            if year == lifetime_years:
                cf_t = _safe_fsum([cf_t, salvage], "cashflow")
            cashflows.append(cf_t)

    npv_eur = _compute_npv(cashflows, discount_rate)
    irr, irr_status, irr_roots, sign_changes = _solve_irr(cashflows)
    irr_residual: float | None = None
    if irr is not None:
        try:
            irr_residual = abs(_compute_npv(cashflows, irr))
        except (ValueError, OverflowError, ZeroDivisionError):
            irr_residual = None

    simple_pb, simple_pb_sustained = _compute_payback(cashflows, 0.0)
    disc_pb, disc_pb_sustained = _compute_payback(cashflows, discount_rate)

    log_base = 0.0 if discount_rate == 0.0 else math.log1p(discount_rate)
    pv_inflow_terms: list[float] = []
    pv_outflow_terms: list[float] = []
    undisc_outflows: list[float] = []
    for t, cf in enumerate(cashflows):
        if cf > 0.0:
            pv_inflow_terms.append(_discount_cashflow(cf, t, discount_rate, log_base))
        elif cf < 0.0:
            pv_outflow_terms.append(_discount_cashflow(-cf, t, discount_rate, log_base))
            undisc_outflows.append(-cf)

    pv_inflows = _safe_fsum(pv_inflow_terms, "pv_inflows")
    pv_outflows = _safe_fsum(pv_outflow_terms, "pv_outflows")
    total_outflows = _safe_fsum(undisc_outflows, "total_outflows")
    net_undiscounted = _safe_fsum(cashflows, "net_undiscounted")

    bcr: float | None = (pv_inflows / pv_outflows) if pv_outflows > 0.0 else None
    roi_pct: float | None = (
        (net_undiscounted / total_outflows) * 100.0 if total_outflows > 0.0 else None
    )
    discounted_roi_pct: float | None = (
        (npv_eur / pv_outflows) * 100.0 if pv_outflows > 0.0 else None
    )

    crf = _capital_recovery_factor(discount_rate, lifetime_years)
    annualized_net_value = npv_eur * crf

    for metric_name, metric_val in (
        ("bcr", bcr),
        ("roi_pct", roi_pct),
        ("discounted_roi_pct", discounted_roi_pct),
        ("annualized_net_value_eur", annualized_net_value),
    ):
        if metric_val is not None and not math.isfinite(metric_val):
            raise ValueError(f"Financial overflow: {metric_name} exceeds float64 range")

    return {
        "discount_rate": discount_rate,
        "project_lifetime_years": lifetime_years,
        "cashflows_eur": list(cashflows),
        "npv_eur": npv_eur,
        "net_undiscounted_cashflow_eur": net_undiscounted,
        "pv_inflows_eur": pv_inflows,
        "pv_outflows_eur": pv_outflows,
        "irr": irr,
        "irr_status": irr_status,
        "irr_roots": list(irr_roots),
        "irr_sign_changes": sign_changes,
        "irr_npv_residual_eur": irr_residual,
        "simple_payback_years": simple_pb,
        "simple_payback_sustained": simple_pb_sustained,
        "discounted_payback_years": disc_pb,
        "discounted_payback_sustained": disc_pb_sustained,
        "bcr": bcr,
        "profitability_index": bcr,
        "roi_pct": roi_pct,
        "discounted_roi_pct": discounted_roi_pct,
        "crf": crf,
        "annualized_net_value_eur": annualized_net_value,
    }


# ---------------------------------------------------------------------------
# Multi-Domain Baseline-Delta Normalization & Exact Accounting
# ---------------------------------------------------------------------------


def _parse_pillar_snapshot(
    snapshot: Mapping[str, Any], side: str
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, Any]], dict[str, Any]]:
    """Validate and extract numeric pillar values, provenance, and finance meta."""
    parsed_metrics: dict[str, dict[str, float]] = {}
    provenance_map: dict[str, dict[str, Any]] = {}
    finance_meta: dict[str, Any] = {}

    for pillar in PILLAR_NAMES:
        raw_pillar = snapshot.get(pillar)
        if raw_pillar is None:
            parsed_metrics[pillar] = {}
            continue
        pillar_map = _validate_mapping(raw_pillar, f"{side}.{pillar}")

        raw_prov = pillar_map.get("provenance")
        if raw_prov is not None:
            prov_map = _validate_mapping(raw_prov, f"{side}.{pillar}.provenance")
            provenance_map[pillar] = _clone_plain(prov_map)

        specs_by_name = {spec.name: spec for spec in _PILLAR_SPECS[pillar]}
        pillar_values: dict[str, float] = {}
        for key, raw_val in pillar_map.items():
            if key == "provenance":
                continue
            if pillar == "finance" and key in _FINANCE_META_KEYS:
                if raw_val is not None:
                    finance_meta[key] = raw_val
                continue
            if key not in specs_by_name:
                raise ValueError(f"Unknown metric '{key}' in {side}.{pillar}")
            if raw_val is None:
                continue
            pillar_values[key] = _validate_metric_value(
                raw_val, specs_by_name[key], f"{side}.{pillar}"
            )

        # Auto-derive total_tco2e from scope 1/2/3 when omitted
        if pillar == "carbon_24_7_cfe":
            scopes = [
                pillar_values[k]
                for k in ("scope1_tco2e", "scope2_tco2e", "scope3_tco2e")
                if k in pillar_values
            ]
            if scopes and "total_tco2e" not in pillar_values:
                pillar_values["total_tco2e"] = _safe_fsum(
                    scopes, f"{side}.carbon_24_7_cfe.total_tco2e"
                )

        parsed_metrics[pillar] = pillar_values

    return parsed_metrics, provenance_map, finance_meta


def _compute_metric_delta(
    spec: _MetricSpec,
    baseline_val: float | None,
    scenario_val: float | None,
) -> dict[str, Any]:
    """Compute exact absolute, oriented-improvement, and safe relative deltas."""
    if baseline_val is None or scenario_val is None:
        return {
            "unit": spec.unit,
            "polarity": spec.polarity,
            "baseline": baseline_val,
            "scenario": scenario_val,
            "delta": None,
            "improvement": None,
            "relative_delta_pct": None,
            "improvement_pct": None,
            "relative_status": "missing_data",
        }

    delta = _safe_fsum([scenario_val, -baseline_val], f"metric.{spec.name}.delta")
    if spec.polarity == "cost":
        improvement = -delta
    else:
        improvement = delta

    if baseline_val == 0.0:
        rel_delta_pct: float | None = None
        imp_pct: float | None = None
        rel_status = (
            "zero_baseline_zero_delta"
            if delta == 0.0
            else "zero_baseline_nonzero_delta"
        )
    else:
        denom = abs(baseline_val)
        raw_rel_delta = (delta / denom) * 100.0
        raw_imp_pct = (improvement / denom) * 100.0
        if math.isfinite(raw_rel_delta) and math.isfinite(raw_imp_pct):
            rel_delta_pct = raw_rel_delta
            imp_pct = raw_imp_pct
            rel_status = "computed"
        else:
            rel_delta_pct = None
            imp_pct = None
            rel_status = "relative_overflow"

    return {
        "unit": spec.unit,
        "polarity": spec.polarity,
        "baseline": baseline_val,
        "scenario": scenario_val,
        "delta": delta,
        "improvement": improvement,
        "relative_delta_pct": rel_delta_pct,
        "improvement_pct": imp_pct,
        "relative_status": rel_status,
    }


def evaluate_scenario_scorecard(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Synthesize a unified 7-pillar baseline-delta KPI scorecard for one scenario.

    Args:
        payload: Dict with keys:
            - ``baseline``: 7-pillar baseline snapshot dict.
            - ``scenario``: 7-pillar flexible/optimized scenario snapshot dict.
            - ``scenario_id``: Optional string identifier (default ``"scenario"``).
            - ``discount_rate``: Optional override discount rate (float > -1.0).
            - ``project_lifetime_years``: Optional override horizon (int >= 1).

    Returns:
        Auditable baseline-delta scorecard dict with per-pillar deltas, exact
        cashflow reconciliation, financial engine output, completeness/provenance
        coverage, and flat headline ``kpi_vector``.
    """
    data = _validate_mapping(payload, "payload")
    scenario_id = _validate_non_empty_str(
        data.get("scenario_id", "scenario"), "scenario_id"
    )
    baseline_raw = _validate_mapping(data.get("baseline", {}), "baseline")
    scenario_raw = _validate_mapping(data.get("scenario", {}), "scenario")

    base_metrics, base_prov, base_fin_meta = _parse_pillar_snapshot(
        baseline_raw, "baseline"
    )
    scen_metrics, scen_prov, scen_fin_meta = _parse_pillar_snapshot(
        scenario_raw, "scenario"
    )

    # Build per-pillar delta tables, coverage stats, and monetary flows
    pillars_out: dict[str, dict[str, Any]] = {}
    coverage_by_pillar: dict[str, dict[str, Any]] = {}

    base_cost_flows: list[float] = []
    scen_cost_flows: list[float] = []
    base_rev_flows: list[float] = []
    scen_rev_flows: list[float] = []
    cost_saving_terms: list[float] = []
    rev_gain_terms: list[float] = []
    pillar_cashflow_contrib: dict[str, dict[str, float]] = {}

    total_expected_metrics = 0
    total_paired_metrics = 0
    active_pillars = 0
    pillars_with_provenance = 0
    missing_pillars: list[str] = []

    for pillar in PILLAR_NAMES:
        specs = _PILLAR_SPECS[pillar]
        b_vals = base_metrics[pillar]
        s_vals = scen_metrics[pillar]

        metric_deltas: dict[str, dict[str, Any]] = {}
        p_cost_savings: list[float] = []
        p_rev_gains: list[float] = []

        b_present = 0
        s_present = 0
        paired_present = 0

        for spec in specs:
            bv = b_vals.get(spec.name)
            sv = s_vals.get(spec.name)
            if bv is not None:
                b_present += 1
            if sv is not None:
                s_present += 1
            if bv is not None and sv is not None:
                paired_present += 1

            metric_deltas[spec.name] = _compute_metric_delta(spec, bv, sv)

            if spec.cashflow_role == "cost_flow" and (bv is not None or sv is not None):
                b_c = bv if bv is not None else 0.0
                s_c = sv if sv is not None else 0.0
                base_cost_flows.append(b_c)
                scen_cost_flows.append(s_c)
                saving = _safe_fsum([b_c, -s_c], f"{pillar}.{spec.name}.saving")
                cost_saving_terms.append(saving)
                p_cost_savings.append(saving)
            elif spec.cashflow_role == "revenue_flow" and (
                bv is not None or sv is not None
            ):
                b_r = bv if bv is not None else 0.0
                s_r = sv if sv is not None else 0.0
                base_rev_flows.append(b_r)
                scen_rev_flows.append(s_r)
                gain = _safe_fsum([s_r, -b_r], f"{pillar}.{spec.name}.gain")
                rev_gain_terms.append(gain)
                p_rev_gains.append(gain)

        p_cs = _safe_fsum(p_cost_savings, f"{pillar}.cost_savings")
        p_rg = _safe_fsum(p_rev_gains, f"{pillar}.revenue_gain")
        pillar_cashflow_contrib[pillar] = {
            "cost_savings_eur": p_cs,
            "revenue_gain_eur": p_rg,
            "net_annual_savings_eur": _safe_fsum(
                [p_cs, p_rg], f"{pillar}.net_annual_savings"
            ),
        }

        expected_cnt = len(specs)
        total_expected_metrics += expected_cnt
        total_paired_metrics += paired_present
        pillar_active = b_present > 0 or s_present > 0
        if pillar_active:
            active_pillars += 1
        else:
            missing_pillars.append(pillar)

        has_prov = pillar in base_prov or pillar in scen_prov
        if pillar_active and has_prov:
            pillars_with_provenance += 1

        coverage_by_pillar[pillar] = {
            "expected_metric_count": expected_cnt,
            "baseline_present_count": b_present,
            "scenario_present_count": s_present,
            "paired_present_count": paired_present,
            "coverage_ratio": paired_present / float(expected_cnt),
            "pillar_active": pillar_active,
            "has_provenance": has_prov,
            "baseline_provenance": base_prov.get(pillar),
            "scenario_provenance": scen_prov.get(pillar),
        }

        pillar_entry: dict[str, Any] = {"metrics": metric_deltas}
        if pillar == "carbon_24_7_cfe":
            for side_name, side_vals in (("baseline", b_vals), ("scenario", s_vals)):
                scope_vals = [
                    side_vals[k]
                    for k in ("scope1_tco2e", "scope2_tco2e", "scope3_tco2e")
                    if k in side_vals
                ]
                if scope_vals and "total_tco2e" in side_vals:
                    scope_total = _safe_fsum(
                        scope_vals, f"{side_name}.carbon_24_7_cfe.scopes"
                    )
                    pillar_entry[f"{side_name}_scope_reconciliation_residual_tco2e"] = (
                        _safe_fsum(
                            [side_vals["total_tco2e"], -scope_total],
                            f"{side_name}.carbon_24_7_cfe.residual",
                        )
                    )
        pillars_out[pillar] = pillar_entry

    # Exact monetary reconciliation
    baseline_total_cost = _safe_fsum(base_cost_flows, "baseline_total_annual_cost")
    scenario_total_cost = _safe_fsum(scen_cost_flows, "scenario_total_annual_cost")
    baseline_total_revenue = _safe_fsum(base_rev_flows, "baseline_total_annual_revenue")
    scenario_total_revenue = _safe_fsum(scen_rev_flows, "scenario_total_annual_revenue")

    baseline_net_position = _safe_fsum(
        [baseline_total_revenue, -baseline_total_cost], "baseline_net_position"
    )
    scenario_net_position = _safe_fsum(
        [scenario_total_revenue, -scenario_total_cost], "scenario_net_position"
    )

    total_cost_savings = _safe_fsum(cost_saving_terms, "total_cost_savings")
    total_revenue_gain = _safe_fsum(rev_gain_terms, "total_revenue_gain")
    annual_net_savings = _safe_fsum(
        [total_cost_savings, total_revenue_gain], "annual_net_savings"
    )
    net_pos_diff = _safe_fsum(
        [scenario_net_position, -baseline_net_position], "net_position_delta"
    )
    reconciliation_residual = _safe_fsum(
        [annual_net_savings, -net_pos_diff], "reconciliation_residual"
    )

    cashflow_reconciliation: dict[str, Any] = {
        "baseline_total_annual_cost_eur": baseline_total_cost,
        "scenario_total_annual_cost_eur": scenario_total_cost,
        "baseline_total_annual_revenue_eur": baseline_total_revenue,
        "scenario_total_annual_revenue_eur": scenario_total_revenue,
        "baseline_net_annual_position_eur": baseline_net_position,
        "scenario_net_annual_position_eur": scenario_net_position,
        "cost_savings_eur": total_cost_savings,
        "revenue_gain_eur": total_revenue_gain,
        "annual_net_savings_eur": annual_net_savings,
        "reconciliation_residual_eur": reconciliation_residual,
        "by_pillar": pillar_cashflow_contrib,
    }

    # Resolve financial parameters & run exact financial engine
    raw_dr = data.get(
        "discount_rate",
        scen_fin_meta.get(
            "discount_rate",
            base_fin_meta.get("discount_rate", _DEFAULT_DISCOUNT_RATE),
        ),
    )
    discount_rate = _validate_discount_rate(raw_dr, "discount_rate")

    raw_life = data.get(
        "project_lifetime_years",
        scen_fin_meta.get(
            "project_lifetime_years",
            base_fin_meta.get(
                "project_lifetime_years", _DEFAULT_PROJECT_LIFETIME_YEARS
            ),
        ),
    )
    lifetime_years = _validate_positive_int(raw_life, "project_lifetime_years")

    base_capex = base_metrics["finance"].get("capex_eur", 0.0)
    scen_capex = scen_metrics["finance"].get("capex_eur", 0.0)
    incremental_capex = _safe_fsum([scen_capex, -base_capex], "incremental_capex")

    base_salvage = base_metrics["finance"].get("salvage_value_eur", 0.0)
    scen_salvage = scen_metrics["finance"].get("salvage_value_eur", 0.0)
    incremental_salvage = _safe_fsum(
        [scen_salvage, -base_salvage], "incremental_salvage"
    )

    explicit_cfs = scen_fin_meta.get("cashflows_eur")
    if explicit_cfs is not None:
        fin_payload: dict[str, Any] = {
            "cashflows_eur": explicit_cfs,
            "discount_rate": discount_rate,
        }
        cashflow_source = "explicit_schedule"
    else:
        fin_payload = {
            "capex_eur": incremental_capex,
            "annual_net_savings_eur": annual_net_savings,
            "project_lifetime_years": lifetime_years,
            "salvage_value_eur": incremental_salvage,
            "annual_escalation_rate": scen_fin_meta.get("annual_escalation_rate", 0.0),
            "discount_rate": discount_rate,
        }
        cashflow_source = "reconciled_snapshot"

    fin_result = evaluate_financial_metrics(fin_payload)

    # Levelized cost deltas (scenario - baseline; negative = cheaper)
    levelized_cost_deltas: dict[str, float | None] = {
        "lcoe_delta_eur_per_mwh": pillars_out["electricity_markets"]["metrics"][
            "lcoe_eur_per_mwh"
        ]["delta"],
        "lcos_delta_eur_per_mwh": pillars_out["electricity_markets"]["metrics"][
            "lcos_eur_per_mwh"
        ]["delta"],
        "lcoh_delta_eur_per_mwh": pillars_out["heat_multi_carrier"]["metrics"][
            "lcoh_eur_per_mwh"
        ]["delta"],
        "lcoh2_delta_eur_per_kg": pillars_out["hydrogen_p2x"]["metrics"][
            "lcoh2_eur_per_kg"
        ]["delta"],
    }

    # Carbon abatement & derived Marginal Abatement Cost (MAC)
    base_co2 = base_metrics["carbon_24_7_cfe"].get("total_tco2e")
    scen_co2 = scen_metrics["carbon_24_7_cfe"].get("total_tco2e")
    abated_tco2e: float | None = (
        _safe_fsum([base_co2, -scen_co2], "abated_tco2e")
        if base_co2 is not None and scen_co2 is not None
        else None
    )
    computed_mac: float | None = None
    mac_status = "missing_emissions_data"
    if abated_tco2e is not None:
        if abated_tco2e > 0.0:
            raw_mac = (-fin_result["annualized_net_value_eur"]) / abated_tco2e
            if math.isfinite(raw_mac):
                computed_mac = raw_mac
                mac_status = "computed"
            else:
                computed_mac = None
                mac_status = "overflow"
        else:
            mac_status = "no_abatement"

    carbon_abatement: dict[str, Any] = {
        "baseline_total_tco2e": base_co2,
        "scenario_total_tco2e": scen_co2,
        "abated_tco2e_per_yr": abated_tco2e,
        "computed_mac_eur_per_tco2e": computed_mac,
        "mac_status": mac_status,
    }

    financial_summary: dict[str, Any] = {
        **fin_result,
        "incremental_capex_eur": incremental_capex,
        "incremental_salvage_eur": incremental_salvage,
        "annual_net_savings_eur": annual_net_savings,
        "cashflow_source": cashflow_source,
        "levelized_cost_deltas": levelized_cost_deltas,
        "carbon_abatement": carbon_abatement,
    }

    coverage_summary: dict[str, Any] = {
        "pillars_covered_count": active_pillars,
        "total_pillars": len(PILLAR_NAMES),
        "pillar_coverage_ratio": active_pillars / float(len(PILLAR_NAMES)),
        "overall_metric_coverage_ratio": (
            total_paired_metrics / float(total_expected_metrics)
        ),
        "overall_provenance_coverage_ratio": (
            pillars_with_provenance / float(active_pillars)
            if active_pillars > 0
            else 0.0
        ),
        "missing_pillars": missing_pillars,
        "by_pillar": coverage_by_pillar,
    }

    # Flat synthesized headline KPI vector for downstream MCDA ranking
    kpi_vector: dict[str, float] = {
        "npv_eur": fin_result["npv_eur"],
        "annual_net_savings_eur": annual_net_savings,
        "incremental_capex_eur": incremental_capex,
        "overall_metric_coverage_ratio": coverage_summary[
            "overall_metric_coverage_ratio"
        ],
    }
    if fin_result["irr"] is not None:
        kpi_vector["irr"] = fin_result["irr"]
    if fin_result["bcr"] is not None:
        kpi_vector["bcr"] = fin_result["bcr"]
    if fin_result["discounted_payback_years"] is not None:
        kpi_vector["discounted_payback_years"] = fin_result["discounted_payback_years"]
    if abated_tco2e is not None:
        kpi_vector["abated_tco2e_per_yr"] = abated_tco2e
    if computed_mac is not None:
        kpi_vector["computed_mac_eur_per_tco2e"] = computed_mac

    peak_imp = pillars_out["electricity_markets"]["metrics"]["peak_demand_kw"][
        "improvement"
    ]
    if peak_imp is not None:
        kpi_vector["peak_demand_reduction_kw"] = peak_imp

    # Include all scenario-side metric values directly under their canonical names
    for pillar in PILLAR_NAMES:
        for m_name, m_val in scen_metrics[pillar].items():
            kpi_vector[m_name] = m_val

    return {
        "scenario_id": scenario_id,
        "pillars": pillars_out,
        "cashflow_reconciliation": cashflow_reconciliation,
        "financial_summary": financial_summary,
        "coverage": coverage_summary,
        "kpi_vector": kpi_vector,
    }


# ---------------------------------------------------------------------------
# Multi-Criteria Decision Analysis (MCDA), TOPSIS, Pareto Frontier & OAT
# ---------------------------------------------------------------------------


def _normalize_direction(raw_dir: Any, crit_name: str) -> Literal["benefit", "cost"]:
    if not isinstance(raw_dir, str):
        raise ValueError(f"Direction for criterion '{crit_name}' must be a string")
    key = raw_dir.strip().lower()
    if key in ("benefit", "maximize", "max", "higher_is_better"):
        return "benefit"
    if key in ("cost", "minimize", "min", "lower_is_better"):
        return "cost"
    raise ValueError(
        f"Invalid direction '{raw_dir}' for criterion '{crit_name}'; "
        "expected 'benefit' or 'cost'"
    )


def _competition_ranks(
    scenario_ids: Sequence[str], scores: Sequence[float]
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Compute descending competition ranks (1, 1, 3) with deterministic tie order."""
    indexed = sorted(
        range(len(scenario_ids)),
        key=lambda i: (-scores[i], scenario_ids[i]),
    )
    ranks: dict[str, int] = {}
    leaderboard: list[dict[str, Any]] = []
    prev_score: float | None = None
    current_rank = 1

    for pos, idx in enumerate(indexed):
        score = scores[idx]
        if prev_score is None or abs(score - prev_score) > _TIE_TOL:
            current_rank = pos + 1
            prev_score = score
        sid = scenario_ids[idx]
        ranks[sid] = current_rank
        leaderboard.append(
            {
                "rank": current_rank,
                "scenario_id": sid,
                "score": score,
            }
        )

    return ranks, leaderboard


def _normalize_column_l2(col: Sequence[float]) -> list[float]:
    """Overflow/underflow-safe L2 column normalization via ``math.hypot``."""
    denom = math.hypot(*col)
    if denom == 0.0:
        return [0.0] * len(col)
    if not math.isfinite(denom):
        col_scale = max(abs(v) for v in col)
        scaled = [v / col_scale for v in col]
        scaled_denom = math.hypot(*scaled)
        return [v / scaled_denom for v in scaled]
    return [v / denom for v in col]


def _compute_weighted_sum_minmax(
    scenario_ids: Sequence[str],
    crit_names: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    weights: Sequence[float],
    matrix: Sequence[Sequence[float]],
) -> dict[str, Any]:
    m = len(scenario_ids)
    n = len(crit_names)
    norm_matrix: list[list[float]] = [[0.0] * n for _ in range(m)]

    for j in range(n):
        col = [matrix[i][j] for i in range(m)]
        c_min = min(col)
        c_max = max(col)
        span = c_max - c_min
        if span == 0.0:
            for i in range(m):
                norm_matrix[i][j] = 1.0
        elif not math.isfinite(span):
            half_min = c_min * 0.5
            half_max = c_max * 0.5
            half_span = half_max - half_min
            if directions[j] == "benefit":
                for i in range(m):
                    norm_matrix[i][j] = (matrix[i][j] * 0.5 - half_min) / half_span
            else:
                for i in range(m):
                    norm_matrix[i][j] = (half_max - matrix[i][j] * 0.5) / half_span
        elif directions[j] == "benefit":
            for i in range(m):
                norm_matrix[i][j] = (matrix[i][j] - c_min) / span
        else:
            for i in range(m):
                norm_matrix[i][j] = (c_max - matrix[i][j]) / span

    scores = [
        _safe_fsum([weights[j] * norm_matrix[i][j] for j in range(n)], "ws_minmax")
        for i in range(m)
    ]
    ranks, leaderboard = _competition_ranks(scenario_ids, scores)
    return {
        "scores": {scenario_ids[i]: scores[i] for i in range(m)},
        "ranks": ranks,
        "leaderboard": leaderboard,
        "normalized_matrix": {
            scenario_ids[i]: {crit_names[j]: norm_matrix[i][j] for j in range(n)}
            for i in range(m)
        },
    }


def _compute_weighted_sum_vector(
    scenario_ids: Sequence[str],
    crit_names: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    weights: Sequence[float],
    matrix: Sequence[Sequence[float]],
) -> dict[str, Any]:
    m = len(scenario_ids)
    n = len(crit_names)
    norm_matrix: list[list[float]] = [[0.0] * n for _ in range(m)]

    for j in range(n):
        norm_col = _normalize_column_l2([matrix[i][j] for i in range(m)])
        for i in range(m):
            norm_matrix[i][j] = norm_col[i]

    scores: list[float] = []
    for i in range(m):
        terms = [
            (weights[j] * norm_matrix[i][j])
            if directions[j] == "benefit"
            else (-weights[j] * norm_matrix[i][j])
            for j in range(n)
        ]
        scores.append(_safe_fsum(terms, "ws_vector"))

    ranks, leaderboard = _competition_ranks(scenario_ids, scores)
    return {
        "scores": {scenario_ids[i]: scores[i] for i in range(m)},
        "ranks": ranks,
        "leaderboard": leaderboard,
        "normalized_matrix": {
            scenario_ids[i]: {crit_names[j]: norm_matrix[i][j] for j in range(n)}
            for i in range(m)
        },
    }


def _compute_topsis(
    scenario_ids: Sequence[str],
    crit_names: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    weights: Sequence[float],
    matrix: Sequence[Sequence[float]],
) -> dict[str, Any]:
    """Exact TOPSIS (Hwang & Yoon, 1981) with clean degenerate-case handling."""
    m = len(scenario_ids)
    n = len(crit_names)
    weighted_matrix: list[list[float]] = [[0.0] * n for _ in range(m)]

    for j in range(n):
        norm_col = _normalize_column_l2([matrix[i][j] for i in range(m)])
        w_j = weights[j]
        for i in range(m):
            weighted_matrix[i][j] = w_j * norm_col[i]

    ideal_pos: list[float] = []
    ideal_neg: list[float] = []
    for j in range(n):
        col = [weighted_matrix[i][j] for i in range(m)]
        if directions[j] == "benefit":
            ideal_pos.append(max(col))
            ideal_neg.append(min(col))
        else:
            ideal_pos.append(min(col))
            ideal_neg.append(max(col))

    d_plus: list[float] = []
    d_minus: list[float] = []
    closeness: list[float] = []
    degenerate_all_equal = True

    for i in range(m):
        dp = math.hypot(*(weighted_matrix[i][j] - ideal_pos[j] for j in range(n)))
        dm = math.hypot(*(weighted_matrix[i][j] - ideal_neg[j] for j in range(n)))
        d_plus.append(dp)
        d_minus.append(dm)
        total_d = _safe_fsum([dp, dm], "topsis_distance")
        if total_d > 0.0:
            degenerate_all_equal = False
            c_i = min(1.0, max(0.0, dm / total_d))
        else:
            # All scenarios identical on all weighted criteria -> neutral tie 0.5
            c_i = 0.5
        closeness.append(c_i)

    ranks, leaderboard = _competition_ranks(scenario_ids, closeness)
    return {
        "closeness_coefficients": {scenario_ids[i]: closeness[i] for i in range(m)},
        "d_plus": {scenario_ids[i]: d_plus[i] for i in range(m)},
        "d_minus": {scenario_ids[i]: d_minus[i] for i in range(m)},
        "ideal_positive": {crit_names[j]: ideal_pos[j] for j in range(n)},
        "ideal_negative": {crit_names[j]: ideal_neg[j] for j in range(n)},
        "weighted_matrix": {
            scenario_ids[i]: {crit_names[j]: weighted_matrix[i][j] for j in range(n)}
            for i in range(m)
        },
        "ranks": ranks,
        "leaderboard": leaderboard,
        "degenerate_all_equal": degenerate_all_equal,
    }


def _compute_pareto(
    scenario_ids: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    matrix: Sequence[Sequence[float]],
) -> dict[str, Any]:
    """Compute exact Pareto dominance frontier, matrix, attribution, and layers."""
    m = len(scenario_ids)
    n = len(directions)

    oriented: list[list[float]] = [
        [
            matrix[i][j] if directions[j] == "benefit" else -matrix[i][j]
            for j in range(n)
        ]
        for i in range(m)
    ]

    dom_bool: list[list[bool]] = [[False] * m for _ in range(m)]
    for a in range(m):
        ua = oriented[a]
        for b in range(m):
            if a == b:
                continue
            ub = oriented[b]
            all_ge = True
            any_gt = False
            for j in range(n):
                if ua[j] < ub[j]:
                    all_ge = False
                    break
                if ua[j] > ub[j]:
                    any_gt = True
            if all_ge and any_gt:
                dom_bool[a][b] = True

    dominance_matrix: dict[str, dict[str, bool]] = {
        scenario_ids[a]: {scenario_ids[b]: dom_bool[a][b] for b in range(m)}
        for a in range(m)
    }
    dominates: dict[str, list[str]] = {
        scenario_ids[a]: [scenario_ids[b] for b in range(m) if dom_bool[a][b]]
        for a in range(m)
    }
    dominated_by: dict[str, list[str]] = {
        scenario_ids[b]: [scenario_ids[a] for a in range(m) if dom_bool[a][b]]
        for b in range(m)
    }

    pareto_frontier = [sid for sid in scenario_ids if len(dominated_by[sid]) == 0]
    dominated_scenarios = [sid for sid in scenario_ids if len(dominated_by[sid]) > 0]

    # Non-dominated sorting layers
    remaining = set(range(m))
    pareto_layers: list[list[str]] = []
    while remaining:
        layer_indices = [
            b
            for b in sorted(remaining)
            if not any(dom_bool[a][b] for a in remaining if a != b)
        ]
        pareto_layers.append([scenario_ids[i] for i in layer_indices])
        for idx in layer_indices:
            remaining.remove(idx)

    return {
        "pareto_frontier": pareto_frontier,
        "dominated_scenarios": dominated_scenarios,
        "dominance_matrix": dominance_matrix,
        "dominates": dominates,
        "dominated_by": dominated_by,
        "pareto_layers": pareto_layers,
    }


def _evaluate_method_scores_and_ranks(
    method: OatMethod,
    scenario_ids: Sequence[str],
    crit_names: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    weights: Sequence[float],
    matrix: Sequence[Sequence[float]],
) -> tuple[dict[str, float], dict[str, int], list[str]]:
    if method == "topsis":
        res = _compute_topsis(scenario_ids, crit_names, directions, weights, matrix)
        scores = res["closeness_coefficients"]
    elif method == "weighted_sum_minmax":
        res = _compute_weighted_sum_minmax(
            scenario_ids, crit_names, directions, weights, matrix
        )
        scores = res["scores"]
    else:
        res = _compute_weighted_sum_vector(
            scenario_ids, crit_names, directions, weights, matrix
        )
        scores = res["scores"]
    ranking = [entry["scenario_id"] for entry in res["leaderboard"]]
    return scores, res["ranks"], ranking


def _has_rank_reversal(
    scenario_ids: Sequence[str],
    base_ranks: Mapping[str, int],
    new_ranks: Mapping[str, int],
) -> bool:
    """Detect whether any scenario's competition rank changed under perturbation."""
    for sid in scenario_ids:
        if base_ranks[sid] != new_ranks[sid]:
            return True
    return False


def _compute_oat_sensitivity(
    scenario_ids: Sequence[str],
    crit_names: Sequence[str],
    directions: Sequence[Literal["benefit", "cost"]],
    base_weights: Sequence[float],
    matrix: Sequence[Sequence[float]],
    delta: float,
    method: OatMethod,
    perturbation_mode: PerturbationMode,
) -> dict[str, Any]:
    """Run One-at-a-Time (OAT) +/- delta weight perturbation sensitivity analysis."""
    base_scores, base_ranks, base_ranking = _evaluate_method_scores_and_ranks(
        method, scenario_ids, crit_names, directions, base_weights, matrix
    )
    base_top_ids = sorted(sid for sid in scenario_ids if base_ranks[sid] == 1)

    trials: list[dict[str, Any]] = []
    per_criterion: dict[str, dict[str, Any]] = {}
    top_stable_count = 0
    full_stable_count = 0
    any_reversal_overall = False

    n = len(crit_names)
    for j in range(n):
        c_name = crit_names[j]
        crit_max_shift = 0.0
        crit_top_changed = False
        crit_any_reversal = False

        for sign_label, signed_delta in (("-", -delta), ("+", delta)):
            perturbed = list(base_weights)
            if perturbation_mode == "relative":
                perturbed[j] = max(0.0, base_weights[j] * (1.0 + signed_delta))
            else:
                perturbed[j] = max(0.0, base_weights[j] + signed_delta)

            w_total = _safe_fsum(perturbed, "oat_weights")
            if w_total <= 0.0:
                # Only possible if single criterion reduced to 0; keep normalized base
                norm_w = list(base_weights)
            else:
                norm_w = [w / w_total for w in perturbed]

            p_scores, p_ranks, p_ranking = _evaluate_method_scores_and_ranks(
                method, scenario_ids, crit_names, directions, norm_w, matrix
            )
            p_top_ids = sorted(sid for sid in scenario_ids if p_ranks[sid] == 1)
            top_changed = p_top_ids != base_top_ids
            reversal = _has_rank_reversal(scenario_ids, base_ranks, p_ranks)
            rank_changes = {sid: p_ranks[sid] - base_ranks[sid] for sid in scenario_ids}
            max_shift = max(
                abs(p_scores[sid] - base_scores[sid]) for sid in scenario_ids
            )

            if not top_changed:
                top_stable_count += 1
            if not reversal:
                full_stable_count += 1
            if reversal:
                any_reversal_overall = True

            crit_max_shift = max(crit_max_shift, max_shift)
            crit_top_changed = crit_top_changed or top_changed
            crit_any_reversal = crit_any_reversal or reversal

            trials.append(
                {
                    "criterion": c_name,
                    "direction": sign_label,
                    "delta": signed_delta,
                    "perturbed_weights": {crit_names[k]: norm_w[k] for k in range(n)},
                    "top_scenario_id": p_top_ids[0],
                    "top_scenario_ids": p_top_ids,
                    "ranking": p_ranking,
                    "ranks": p_ranks,
                    "rank_changes": rank_changes,
                    "top_rank_changed": top_changed,
                    "any_rank_reversal": reversal,
                    "max_score_shift": max_shift,
                }
            )

        per_criterion[c_name] = {
            "max_score_shift": crit_max_shift,
            "top_rank_changed": crit_top_changed,
            "any_rank_reversal": crit_any_reversal,
        }

    total_trials = len(trials)
    most_sensitive: str | None = None
    best_shift = 0.0
    for c_name in crit_names:
        shift = per_criterion[c_name]["max_score_shift"]
        if shift > best_shift:
            best_shift = shift
            most_sensitive = c_name

    return {
        "method": method,
        "perturbation_mode": perturbation_mode,
        "delta": delta,
        "base_top_scenario_id": base_top_ids[0],
        "base_top_scenario_ids": base_top_ids,
        "base_ranking": base_ranking,
        "total_trials": total_trials,
        "top_rank_stable_count": top_stable_count,
        "top_rank_stability_rate": (
            top_stable_count / float(total_trials) if total_trials > 0 else 1.0
        ),
        "full_order_stability_rate": (
            full_stable_count / float(total_trials) if total_trials > 0 else 1.0
        ),
        "rank_reversal_detected": any_reversal_overall,
        "most_sensitive_criterion": most_sensitive,
        "per_criterion_sensitivity": per_criterion,
        "trials": trials,
    }


def rank_scenarios_mcda(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Rank EMS scenarios via Weighted-Sum, TOPSIS, Pareto frontier, and OAT.

    Args:
        payload: Dict with keys:
            - ``scenarios``: Non-empty sequence of
              ``{"scenario_id": str, "metrics": {criterion_name: float}}``.
            - ``criteria``: Non-empty sequence of
              ``{"name": str, "weight": float >= 0, "direction": "benefit"|"cost"}``.
            - ``oat_delta``: Perturbation size in ``(0, 1)`` (default 0.10).
            - ``oat_method``: ``"topsis"`` (default), ``"weighted_sum_minmax"``,
              or ``"weighted_sum_vector"``.
            - ``oat_perturbation_mode``: ``"relative"`` (default) or ``"additive"``.

    Returns:
        Dict with ``normalized_weights``, ``weighted_sum_minmax``,
        ``weighted_sum_vector``, ``topsis``, ``pareto``, and ``oat_sensitivity``.
    """
    data = _validate_mapping(payload, "payload")

    raw_scenarios = data.get("scenarios")
    if (
        not isinstance(raw_scenarios, Sequence)
        or isinstance(raw_scenarios, (str, bytes))
        or len(raw_scenarios) == 0
    ):
        raise ValueError("scenarios must be a non-empty sequence")

    raw_criteria = data.get("criteria")
    if (
        not isinstance(raw_criteria, Sequence)
        or isinstance(raw_criteria, (str, bytes))
        or len(raw_criteria) == 0
    ):
        raise ValueError("criteria must be a non-empty sequence")

    oat_delta = _validate_finite_float(
        data.get("oat_delta", _DEFAULT_OAT_DELTA), "oat_delta"
    )
    if oat_delta <= 0.0 or oat_delta >= 1.0:
        raise ValueError(f"oat_delta must be strictly in (0, 1), got {oat_delta}")

    raw_method = data.get("oat_method", "topsis")
    if raw_method not in ("topsis", "weighted_sum_minmax", "weighted_sum_vector"):
        raise ValueError(f"Invalid oat_method: {raw_method!r}")
    oat_method: OatMethod = raw_method

    raw_mode = data.get("oat_perturbation_mode", "relative")
    if raw_mode not in ("relative", "additive"):
        raise ValueError(f"Invalid oat_perturbation_mode: {raw_mode!r}")
    perturbation_mode: PerturbationMode = raw_mode

    # Validate criteria
    crit_names: list[str] = []
    seen_crit: set[str] = set()
    raw_weights: list[float] = []
    directions: list[Literal["benefit", "cost"]] = []
    for idx, item in enumerate(raw_criteria):
        cmap = _validate_mapping(item, f"criteria[{idx}]")
        c_name = _validate_non_empty_str(cmap.get("name"), f"criteria[{idx}].name")
        if c_name in seen_crit:
            raise ValueError(f"Duplicate criterion name: '{c_name}'")
        seen_crit.add(c_name)
        weight = _validate_non_negative_float(
            cmap.get("weight"), f"criteria[{idx}].weight"
        )
        direction = _normalize_direction(cmap.get("direction"), c_name)
        crit_names.append(c_name)
        raw_weights.append(weight)
        directions.append(direction)

    weight_total = _safe_fsum(raw_weights, "criteria_weights")
    if weight_total <= 0.0:
        raise ValueError("Total criteria weight must be > 0.0")
    norm_weights = [w / weight_total for w in raw_weights]

    # Validate scenarios and build decision matrix
    scenario_ids: list[str] = []
    seen_sids: set[str] = set()
    matrix: list[list[float]] = []
    for idx, s_item in enumerate(raw_scenarios):
        smap = _validate_mapping(s_item, f"scenarios[{idx}]")
        sid = _validate_non_empty_str(
            smap.get("scenario_id"), f"scenarios[{idx}].scenario_id"
        )
        if sid in seen_sids:
            raise ValueError(f"Duplicate scenario_id: '{sid}'")
        seen_sids.add(sid)
        metrics_map = _validate_mapping(
            smap.get("metrics"), f"scenarios[{idx}].metrics"
        )
        row: list[float] = []
        for c_name in crit_names:
            if c_name not in metrics_map:
                raise ValueError(
                    f"Scenario '{sid}' is missing required criterion '{c_name}'"
                )
            row.append(
                _validate_finite_float(
                    metrics_map[c_name], f"scenarios[{sid}].metrics.{c_name}"
                )
            )
        scenario_ids.append(sid)
        matrix.append(row)

    ws_minmax = _compute_weighted_sum_minmax(
        scenario_ids, crit_names, directions, norm_weights, matrix
    )
    ws_vector = _compute_weighted_sum_vector(
        scenario_ids, crit_names, directions, norm_weights, matrix
    )
    topsis = _compute_topsis(scenario_ids, crit_names, directions, norm_weights, matrix)
    pareto = _compute_pareto(scenario_ids, directions, matrix)
    oat = _compute_oat_sensitivity(
        scenario_ids,
        crit_names,
        directions,
        norm_weights,
        matrix,
        oat_delta,
        oat_method,
        perturbation_mode,
    )

    return {
        "scenario_count": len(scenario_ids),
        "criteria_count": len(crit_names),
        "normalized_weights": {
            crit_names[j]: norm_weights[j] for j in range(len(crit_names))
        },
        "weighted_sum_minmax": ws_minmax,
        "weighted_sum_vector": ws_vector,
        "topsis": topsis,
        "pareto": pareto,
        "oat_sensitivity": oat,
    }


# ---------------------------------------------------------------------------
# Unified Portfolio Synthesis Entry Point
# ---------------------------------------------------------------------------


def _build_default_criteria(
    scorecards: Mapping[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Select default multi-pillar criteria available across all scenarios."""
    selected: list[dict[str, Any]] = []
    for name, weight, direction in _DEFAULT_MCDA_CANDIDATES:
        if all(name in sc["kpi_vector"] for sc in scorecards.values()):
            selected.append({"name": name, "weight": weight, "direction": direction})
    if not selected:
        selected = [
            {"name": "npv_eur", "weight": 0.6, "direction": "benefit"},
            {
                "name": "annual_net_savings_eur",
                "weight": 0.4,
                "direction": "benefit",
            },
        ]
    return selected


def evaluate_ems_portfolio_scorecard(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate a multi-scenario EMS portfolio against a shared baseline.

    Combines 7-pillar baseline-delta accounting, exact financial metrics,
    completeness/provenance coverage, and full MCDA + Pareto + OAT ranking.

    Args:
        payload: Dict with keys:
            - ``baseline``: Shared 7-pillar baseline snapshot dict.
            - ``scenarios``: Non-empty sequence of scenario dicts, each having
              ``scenario_id`` and either direct pillar keys or a nested
              ``pillars`` dict.
            - ``criteria``: Optional MCDA criteria specification; defaults to
              synthesized multi-pillar KPIs present across all scenarios.
            - ``discount_rate``: Optional portfolio-level discount rate override.
            - ``project_lifetime_years``: Optional portfolio-level lifetime.
            - ``oat_delta``: OAT weight perturbation size in ``(0, 1)``
              (default 0.10).
            - ``oat_method``: OAT ranking method (default ``"topsis"``).
            - ``oat_perturbation_mode``: ``"relative"`` or ``"additive"``.

    Returns:
        Unified portfolio scorecard dict with ``scenario_scorecards``,
        ``mcda_ranking``, and ``portfolio_summary``.
    """
    data = _validate_mapping(payload, "payload")
    baseline = _validate_mapping(data.get("baseline", {}), "baseline")
    raw_scenarios = data.get("scenarios")
    if (
        not isinstance(raw_scenarios, Sequence)
        or isinstance(raw_scenarios, (str, bytes))
        or len(raw_scenarios) == 0
    ):
        raise ValueError("scenarios must be a non-empty sequence")

    scorecards: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    seen_ids: set[str] = set()

    for idx, raw_scen in enumerate(raw_scenarios):
        smap = _validate_mapping(raw_scen, f"scenarios[{idx}]")
        sid = _validate_non_empty_str(
            smap.get("scenario_id"), f"scenarios[{idx}].scenario_id"
        )
        if sid in seen_ids:
            raise ValueError(f"Duplicate scenario_id: '{sid}'")
        seen_ids.add(sid)

        if "pillars" in smap and smap["pillars"] is not None:
            scen_snapshot = _validate_mapping(
                smap["pillars"], f"scenarios[{idx}].pillars"
            )
        else:
            scen_snapshot = {
                p: smap[p] for p in PILLAR_NAMES if p in smap and smap[p] is not None
            }

        sc_payload: dict[str, Any] = {
            "scenario_id": sid,
            "baseline": baseline,
            "scenario": scen_snapshot,
        }
        if "discount_rate" in data and data["discount_rate"] is not None:
            sc_payload["discount_rate"] = data["discount_rate"]
        if (
            "project_lifetime_years" in data
            and data["project_lifetime_years"] is not None
        ):
            sc_payload["project_lifetime_years"] = data["project_lifetime_years"]

        scorecards[sid] = evaluate_scenario_scorecard(sc_payload)
        ordered_ids.append(sid)

    raw_criteria = data.get("criteria")
    criteria = (
        raw_criteria
        if raw_criteria is not None
        else _build_default_criteria(scorecards)
    )

    mcda_scenarios = [
        {
            "scenario_id": sid,
            "metrics": scorecards[sid]["kpi_vector"],
        }
        for sid in ordered_ids
    ]

    mcda_payload: dict[str, Any] = {
        "scenarios": mcda_scenarios,
        "criteria": criteria,
        "oat_delta": data.get("oat_delta", _DEFAULT_OAT_DELTA),
        "oat_method": data.get("oat_method", "topsis"),
        "oat_perturbation_mode": data.get("oat_perturbation_mode", "relative"),
    }
    mcda_ranking = rank_scenarios_mcda(mcda_payload)

    best_topsis = mcda_ranking["topsis"]["leaderboard"][0]["scenario_id"]
    best_ws_minmax = mcda_ranking["weighted_sum_minmax"]["leaderboard"][0][
        "scenario_id"
    ]
    # Ties resolve to the smallest scenario_id, matching the MCDA leaderboards.
    best_npv_id = min(
        ordered_ids,
        key=lambda sid: (-scorecards[sid]["financial_summary"]["npv_eur"], sid),
    )
    avg_coverage = _safe_fsum(
        [
            scorecards[sid]["coverage"]["overall_metric_coverage_ratio"]
            for sid in ordered_ids
        ],
        "mean_metric_coverage_ratio",
    ) / float(len(ordered_ids))

    return {
        "scenario_count": len(ordered_ids),
        "scenario_ids": ordered_ids,
        "scenario_scorecards": scorecards,
        "mcda_ranking": mcda_ranking,
        "portfolio_summary": {
            "best_topsis_scenario_id": best_topsis,
            "best_weighted_sum_scenario_id": best_ws_minmax,
            "best_npv_scenario_id": best_npv_id,
            "pareto_frontier": mcda_ranking["pareto"]["pareto_frontier"],
            "top_rank_stability_rate": mcda_ranking["oat_sensitivity"][
                "top_rank_stability_rate"
            ],
            "rank_reversal_detected": mcda_ranking["oat_sensitivity"][
                "rank_reversal_detected"
            ],
            "mean_metric_coverage_ratio": avg_coverage,
        },
    }
