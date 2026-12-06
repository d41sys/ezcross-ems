"""ENTSO-E / IEEE 2030.5 VPP portfolio aggregation, firm capacity & dispatch engine.

Pure calculation module (stdlib-only, zero DB/IO, dict in / dict out).

Capabilities:
1. Exact Probabilistic Firm Capacity & N-k Reliability:
   - Exact discrete Poisson-Binomial subset-sum convolution for <= 16 stochastic
     assets (100% deterministic, float64-exact via ``math.fsum``).
   - Provably conservative floor-quantized discrete DP convolution for > 16
     stochastic assets (guaranteed ``P(X >= P_firm) >= alpha``, zero Monte Carlo).
   - Expected capacity, variance/std, N-1 / N-2 worst-case outage capacity,
     and portfolio diversity (pooling) gain.
2. ENTSO-E Market Prequalification Screening (FCR / aFRR / mFRR):
   - Evaluates asset & portfolio deliverable capacity within full activation
     time, sustained duration, latency, ramp rate, and minimum bid size gates,
     reporting probabilistic prequalified firm capacity and bottleneck reasons.
3. Merit-Order VPP Activation Dispatch & Financial Settlement:
   - Multi-step activation dispatch respecting per-step availability derating,
     inter-step ramp limits, and per-event energy duration budgets (with
     recovery between distinct activation events).
   - Compares equal-pro-rata baseline against cost-optimal merit-order dispatch
     with guaranteed cost, shortfall, and cost+penalty dominance, exact per-step
     power conservation, and zero-drift ``math.fsum`` settlement reconciliation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Public & module-level default constants
# ---------------------------------------------------------------------------
VALID_ASSET_TYPES: frozenset[str] = frozenset(
    {
        "bess",
        "flexible_load",
        "chp",
        "genset",
        "pv_curtailable",
        "wind_curtailable",
        "ev_fleet",
        "heat_pump",
    }
)

DEFAULT_ENTSOE_PRODUCT_SPECS: dict[str, dict[str, float]] = {
    "fcr": {
        "max_response_time_s": 30.0,
        "full_activation_time_s": 30.0,
        "min_duration_hours": 0.25,
        "min_bid_kw": 100.0,
    },
    "afrr": {
        "max_response_time_s": 300.0,
        "full_activation_time_s": 300.0,
        "min_duration_hours": 1.0,
        "min_bid_kw": 1000.0,
    },
    "mfrr": {
        "max_response_time_s": 750.0,
        "full_activation_time_s": 750.0,
        "min_duration_hours": 1.0,
        "min_bid_kw": 1000.0,
    },
}

_DEFAULT_CONFIDENCE_LEVEL: float = 0.95
_DEFAULT_EXACT_ENUMERATION_LIMIT: int = 16
_DEFAULT_QUANTIZATION_BINS: int = 2000
_DEFAULT_STEP_HOURS: float = 1.0
_MAX_REALLOCATION_SWEEPS: int = 4


# ---------------------------------------------------------------------------
# Internal validated data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _DERAsset:
    asset_id: str
    asset_type: str
    p_max_kw: float
    availability_prob: float
    ramp_kw_per_min: float
    response_time_s: float
    max_duration_hours: float
    marginal_activation_cost_eur_per_kwh: float
    co2_kg_per_kwh: float


@dataclass(frozen=True, slots=True)
class _ProductSpec:
    name: str
    max_response_time_s: float
    full_activation_time_s: float
    min_duration_hours: float
    min_bid_kw: float


@dataclass(frozen=True, slots=True)
class _EventDispatch:
    """Per-asset output matrix ``alloc[asset_idx][local_step]`` over one event."""

    alloc: list[list[float]]
    step_delivered_kw: list[float]
    step_shortfall_kw: list[float]
    delivered_kwh: float
    shortfall_kwh: float
    activation_cost_eur: float
    penalty_eur: float
    total_cost_and_penalty_eur: float


# ---------------------------------------------------------------------------
# Validation & numerical helpers
# ---------------------------------------------------------------------------
def _tol(scale: float) -> float:
    """Magnitude-scaled floating-point tolerance."""
    return max(1e-12, 1e-9 * abs(scale))


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be >= 0.0, got {result}")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be > 0.0, got {result}")
    return result


def _require_int(value: Any, name: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_confidence_level(confidence_level: Any) -> float:
    alpha = _require_finite_float(confidence_level, "confidence_level")
    if not (0.0 < alpha < 1.0):
        raise ValueError(
            f"confidence_level must be strictly inside (0, 1), got {alpha}"
        )
    return alpha


def _parse_assets(assets: Sequence[Mapping[str, Any]]) -> list[_DERAsset]:
    if isinstance(assets, (str, bytes)) or not isinstance(assets, Sequence):
        raise ValueError("assets must be a non-empty sequence of asset mappings")
    if len(assets) == 0:
        raise ValueError("assets must be a non-empty sequence")

    parsed: list[_DERAsset] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(assets):
        if not isinstance(raw, Mapping):
            raise ValueError(f"assets[{idx}] must be a mapping")

        raw_id = raw.get("asset_id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"assets[{idx}].asset_id must be a non-empty string")
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate asset_id detected: {raw_id!r}")
        seen_ids.add(raw_id)

        raw_type = raw.get("asset_type")
        if not isinstance(raw_type, str) or raw_type not in VALID_ASSET_TYPES:
            raise ValueError(
                f"assets[{idx}].asset_type must be one of "
                f"{sorted(VALID_ASSET_TYPES)}, got {raw_type!r}"
            )

        p_max_kw = _require_non_negative_float(
            raw.get("p_max_kw"), f"assets[{idx}].p_max_kw"
        )
        avail_prob = _require_finite_float(
            raw.get("availability_prob"), f"assets[{idx}].availability_prob"
        )
        if not (0.0 < avail_prob <= 1.0):
            raise ValueError(
                f"assets[{idx}].availability_prob must be in (0, 1], got {avail_prob}"
            )

        ramp_kw_per_min = _require_non_negative_float(
            raw.get("ramp_kw_per_min"), f"assets[{idx}].ramp_kw_per_min"
        )
        response_time_s = _require_non_negative_float(
            raw.get("response_time_s"), f"assets[{idx}].response_time_s"
        )
        max_duration_hours = _require_non_negative_float(
            raw.get("max_duration_hours"), f"assets[{idx}].max_duration_hours"
        )
        marginal_cost = _require_finite_float(
            raw.get("marginal_activation_cost_eur_per_kwh"),
            f"assets[{idx}].marginal_activation_cost_eur_per_kwh",
        )
        raw_co2 = raw.get("co2_kg_per_kwh", 0.0)
        co2_kg_per_kwh = (
            0.0
            if raw_co2 is None
            else _require_non_negative_float(raw_co2, f"assets[{idx}].co2_kg_per_kwh")
        )

        parsed.append(
            _DERAsset(
                asset_id=raw_id,
                asset_type=raw_type,
                p_max_kw=p_max_kw,
                availability_prob=avail_prob,
                ramp_kw_per_min=ramp_kw_per_min,
                response_time_s=response_time_s,
                max_duration_hours=max_duration_hours,
                marginal_activation_cost_eur_per_kwh=marginal_cost,
                co2_kg_per_kwh=co2_kg_per_kwh,
            )
        )
    return parsed


def _parse_series_or_scalar(
    value: float | Sequence[float],
    length: int,
    name: str,
    *,
    non_negative: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{name} must be a finite number or sequence of numbers")
    if isinstance(value, Sequence):
        if len(value) != length:
            raise ValueError(
                f"{name} length ({len(value)}) must match "
                f"activation_request_kw length ({length})"
            )
        out: list[float] = []
        for idx, item in enumerate(value):
            val = (
                _require_non_negative_float(item, f"{name}[{idx}]")
                if non_negative
                else _require_finite_float(item, f"{name}[{idx}]")
            )
            out.append(val)
        return out
    scalar = (
        _require_non_negative_float(value, name)
        if non_negative
        else _require_finite_float(value, name)
    )
    return [scalar] * length


def _parse_product_specs(
    overrides: Mapping[str, Mapping[str, Any]] | None,
) -> list[_ProductSpec]:
    merged: dict[str, dict[str, Any]] = {
        name: dict(spec) for name, spec in DEFAULT_ENTSOE_PRODUCT_SPECS.items()
    }
    if overrides is not None:
        if not isinstance(overrides, Mapping):
            raise ValueError("product_specs must be a mapping of product name -> spec")
        for prod_name, raw_spec in overrides.items():
            if not isinstance(prod_name, str) or not prod_name.strip():
                raise ValueError("product_specs keys must be non-empty strings")
            if not isinstance(raw_spec, Mapping):
                raise ValueError(f"product_specs[{prod_name!r}] must be a mapping")
            base = dict(merged.get(prod_name, {}))
            base.update(raw_spec)
            merged[prod_name] = base

    specs: list[_ProductSpec] = []
    required_keys = (
        "max_response_time_s",
        "full_activation_time_s",
        "min_duration_hours",
        "min_bid_kw",
    )
    for prod_name, spec_dict in merged.items():
        for key in required_keys:
            if key not in spec_dict:
                raise ValueError(
                    f"product_specs[{prod_name!r}] missing required key {key!r}"
                )
        specs.append(
            _ProductSpec(
                name=prod_name,
                max_response_time_s=_require_non_negative_float(
                    spec_dict["max_response_time_s"],
                    f"product_specs[{prod_name!r}].max_response_time_s",
                ),
                full_activation_time_s=_require_non_negative_float(
                    spec_dict["full_activation_time_s"],
                    f"product_specs[{prod_name!r}].full_activation_time_s",
                ),
                min_duration_hours=_require_non_negative_float(
                    spec_dict["min_duration_hours"],
                    f"product_specs[{prod_name!r}].min_duration_hours",
                ),
                min_bid_kw=_require_non_negative_float(
                    spec_dict["min_bid_kw"],
                    f"product_specs[{prod_name!r}].min_bid_kw",
                ),
            )
        )
    return specs


# ---------------------------------------------------------------------------
# Pillar 1: Exact Probabilistic Firm Capacity & N-k Reliability
# ---------------------------------------------------------------------------
def _compute_n_minus_k(capacities: Sequence[float]) -> tuple[float, float]:
    """Return worst-case (N-1, N-2) remaining capacity after largest asset losses."""
    sorted_desc = sorted(capacities, reverse=True)
    n_minus_1 = math.fsum(sorted_desc[1:]) if len(sorted_desc) >= 2 else 0.0
    n_minus_2 = math.fsum(sorted_desc[2:]) if len(sorted_desc) >= 3 else 0.0
    return n_minus_1, n_minus_2


def _solve_exact_firm_capacity(
    stochastic_items: Sequence[tuple[float, float]],
    alpha: float,
) -> tuple[float, float]:
    """Exact discrete distribution convolution for <= 16 stochastic DER assets.

    Returns ``(firm_capacity_kw, achieved_confidence)`` satisfying
    ``P(X >= firm_capacity_kw) >= alpha`` using ``math.fsum`` over tail masses.
    """
    dist: dict[float, float] = {0.0: 1.0}
    for cap, prob in stochastic_items:
        q = 1.0 - prob
        next_dist: dict[float, float] = {}
        for existing_cap, mass in dist.items():
            off_mass = mass * q
            if off_mass > 0.0:
                prev = next_dist.get(existing_cap)
                next_dist[existing_cap] = off_mass if prev is None else prev + off_mass
            on_cap = existing_cap + cap
            on_mass = mass * prob
            if on_mass > 0.0:
                prev_on = next_dist.get(on_cap)
                next_dist[on_cap] = on_mass if prev_on is None else prev_on + on_mass
        dist = next_dist

    # Sort outcomes descending by capacity; binary search smallest prefix whose
    # exact math.fsum tail probability reaches alpha.
    sorted_outcomes = sorted(dist.items(), key=lambda pair: pair[0], reverse=True)
    caps = [pair[0] for pair in sorted_outcomes]
    probs = [pair[1] for pair in sorted_outcomes]

    lo = 0
    hi = len(probs) - 1
    best_idx: int | None = None
    best_tail = 1.0
    while lo <= hi:
        mid = (lo + hi) // 2
        tail = math.fsum(probs[: mid + 1])
        if tail >= alpha:
            best_idx = mid
            best_tail = tail
            hi = mid - 1
        else:
            lo = mid + 1

    if best_idx is None:
        return 0.0, 1.0
    return caps[best_idx], min(1.0, best_tail)


def _solve_quantized_dp_firm_capacity(
    stochastic_items: Sequence[tuple[float, float]],
    alpha: float,
    bins: int,
) -> tuple[float, float]:
    """Conservative floor-quantized discrete DP convolution for > 16 assets.

    Floors each asset capacity ``w_i`` to ``g_i = floor(w_i / delta)`` with
    ``g_i * delta <= w_i`` strictly enforced in float64, ensuring the quantized
    variable ``Y <= X`` pointwise and therefore ``P(X >= P_firm) >= P(Y >= P_firm) >= alpha``.
    """
    total_stoch_kw = math.fsum(cap for cap, _ in stochastic_items)
    if total_stoch_kw <= 0.0:
        return 0.0, 1.0

    delta = total_stoch_kw / float(bins)
    grid_items: list[tuple[int, float]] = []
    total_grid = 0
    for cap, prob in stochastic_items:
        g = math.floor(cap / delta)
        while g > 0 and g * delta > cap:
            g -= 1
        if g > 0:
            grid_items.append((g, prob))
            total_grid += g

    if total_grid == 0:
        return 0.0, 1.0

    dp: list[float] = [0.0] * (total_grid + 1)
    dp[0] = 1.0
    cur_max = 0
    for g, prob in grid_items:
        q = 1.0 - prob
        for k in range(cur_max, -1, -1):
            val = dp[k]
            if val != 0.0:
                dp[k + g] += val * prob
                dp[k] = val * q
        cur_max += g

    # Binary search largest grid level g_star such that math.fsum(dp[g_star:]) >= alpha.
    lo = 0
    hi = total_grid
    best_g = 0
    best_tail = 1.0
    while lo <= hi:
        mid = (lo + hi) // 2
        tail = math.fsum(dp[mid:])
        if tail >= alpha:
            best_g = mid
            best_tail = tail
            lo = mid + 1
        else:
            hi = mid - 1

    if best_g == 0:
        return 0.0, 1.0
    firm_stoch_kw = min(total_stoch_kw, best_g * delta)
    return firm_stoch_kw, min(1.0, best_tail)


def _compute_firm_capacity_core(
    capacities_and_probs: Sequence[tuple[float, float]],
    *,
    alpha: float,
    exact_limit: int,
    quantization_bins: int,
) -> tuple[float, float, str, int | None, int]:
    """Compute ``(firm_kw, achieved_confidence, method, used_bins, stochastic_count)``."""
    certain_caps: list[float] = []
    stochastic_items: list[tuple[float, float]] = []
    for cap, prob in capacities_and_probs:
        if cap <= 0.0:
            continue
        if prob >= 1.0:
            certain_caps.append(cap)
        else:
            stochastic_items.append((cap, prob))

    base_certain_kw = math.fsum(certain_caps)
    stoch_count = len(stochastic_items)
    if stoch_count == 0:
        return base_certain_kw, 1.0, "exact", None, 0

    if stoch_count <= exact_limit:
        firm_stoch_kw, achieved = _solve_exact_firm_capacity(stochastic_items, alpha)
        return (
            math.fsum([base_certain_kw, firm_stoch_kw]),
            achieved,
            "exact",
            None,
            stoch_count,
        )

    firm_stoch_kw, achieved = _solve_quantized_dp_firm_capacity(
        stochastic_items, alpha, quantization_bins
    )
    return (
        math.fsum([base_certain_kw, firm_stoch_kw]),
        achieved,
        "quantized_dp",
        quantization_bins,
        stoch_count,
    )


def calculate_portfolio_firm_capacity(
    assets: Sequence[Mapping[str, Any]],
    *,
    confidence_level: float = _DEFAULT_CONFIDENCE_LEVEL,
    exact_limit: int = _DEFAULT_EXACT_ENUMERATION_LIMIT,
    quantization_bins: int = _DEFAULT_QUANTIZATION_BINS,
) -> dict[str, Any]:
    """Compute exact probabilistic firm capacity, N-1/N-2 reliability & pooling gain.

    Args:
        assets: Non-empty sequence of DER asset dicts with ``asset_id``,
            ``asset_type``, ``p_max_kw`` (kW), ``availability_prob`` in ``(0, 1]``,
            ``ramp_kw_per_min`` (kW/min), ``response_time_s`` (s),
            ``max_duration_hours`` (h), ``marginal_activation_cost_eur_per_kwh``
            (EUR/kWh), and optional ``co2_kg_per_kwh`` (kgCO2/kWh).
        confidence_level: Target reliability ``alpha`` in ``(0, 1)`` such that
            ``P(X >= firm_capacity_kw) >= alpha``.
        exact_limit: Maximum count of stochastic assets solved by exact
            subset-sum convolution before switching to conservative floor-DP.
        quantization_bins: Integer grid resolution for conservative floor-DP.

    Returns:
        Dict with portfolio installed/expected/firm capacity (kW), N-1/N-2
        derated capacities (kW), pooling gain (kW), solver metadata, and
        per-asset breakdown.
    """
    parsed = _parse_assets(assets)
    alpha = _validate_confidence_level(confidence_level)
    limit = _require_int(exact_limit, "exact_limit", minimum=0)
    bins = _require_int(quantization_bins, "quantization_bins", minimum=1)

    caps = [a.p_max_kw for a in parsed]
    total_installed_kw = math.fsum(caps)
    expected_capacity_kw = math.fsum(a.p_max_kw * a.availability_prob for a in parsed)
    variance_kw2 = math.fsum(
        (a.p_max_kw**2) * a.availability_prob * (1.0 - a.availability_prob)
        for a in parsed
    )
    capacity_std_kw = math.sqrt(max(0.0, variance_kw2))
    n_minus_1_kw, n_minus_2_kw = _compute_n_minus_k(caps)

    firm_capacity_kw, achieved_conf, method, used_bins, stoch_count = (
        _compute_firm_capacity_core(
            [(a.p_max_kw, a.availability_prob) for a in parsed],
            alpha=alpha,
            exact_limit=limit,
            quantization_bins=bins,
        )
    )

    breakdown: list[dict[str, Any]] = []
    standalone_firms: list[float] = []
    for asset in parsed:
        standalone_firm = asset.p_max_kw if asset.availability_prob >= alpha else 0.0
        standalone_firms.append(standalone_firm)
        breakdown.append(
            {
                "asset_id": asset.asset_id,
                "asset_type": asset.asset_type,
                "p_max_kw": asset.p_max_kw,
                "availability_prob": asset.availability_prob,
                "expected_kw": asset.p_max_kw * asset.availability_prob,
                "standalone_firm_kw": standalone_firm,
            }
        )

    standalone_sum_kw = math.fsum(standalone_firms)
    pooling_gain_kw = firm_capacity_kw - standalone_sum_kw
    firm_ratio = (
        firm_capacity_kw / total_installed_kw if total_installed_kw > 0.0 else 0.0
    )

    return {
        "asset_count": len(parsed),
        "stochastic_asset_count": stoch_count,
        "confidence_level": alpha,
        "method": method,
        "quantization_bins": used_bins,
        "total_installed_kw": total_installed_kw,
        "expected_capacity_kw": expected_capacity_kw,
        "capacity_std_kw": capacity_std_kw,
        "firm_capacity_kw": firm_capacity_kw,
        "achieved_confidence": achieved_conf,
        "firm_capacity_ratio": firm_ratio,
        "standalone_firm_capacity_sum_kw": standalone_sum_kw,
        "pooling_gain_kw": pooling_gain_kw,
        "n_minus_1_kw": n_minus_1_kw,
        "n_minus_2_kw": n_minus_2_kw,
        "asset_breakdown": breakdown,
    }


# ---------------------------------------------------------------------------
# Pillar 2: ENTSO-E Market Prequalification Screening (FCR / aFRR / mFRR)
# ---------------------------------------------------------------------------
def _screen_single_product(
    assets: Sequence[_DERAsset],
    spec: _ProductSpec,
    *,
    alpha: float,
    exact_limit: int,
    quantization_bins: int,
) -> dict[str, Any]:
    asset_results: list[dict[str, Any]] = []
    deliverable_pairs: list[tuple[float, float]] = []
    deliverable_caps: list[float] = []
    installed_caps: list[float] = []
    eligible_count = 0
    failure_reasons_seen: list[str] = []

    for asset in assets:
        installed_caps.append(asset.p_max_kw)
        latency_failed = asset.response_time_s > spec.max_response_time_s
        duration_failed = asset.max_duration_hours < spec.min_duration_hours
        ramp_window_s = max(0.0, spec.full_activation_time_s - asset.response_time_s)
        ramp_limit_kw = asset.ramp_kw_per_min * ramp_window_s / 60.0

        if latency_failed or duration_failed:
            deliverable_kw = 0.0
        else:
            deliverable_kw = min(asset.p_max_kw, ramp_limit_kw)

        ramp_limited = (
            not latency_failed
            and not duration_failed
            and asset.p_max_kw > 0.0
            and ramp_limit_kw < asset.p_max_kw
        )

        reasons: list[str] = []
        if asset.p_max_kw == 0.0:
            reasons.append("zero_capacity")
        if latency_failed:
            reasons.append("latency")
        if duration_failed:
            reasons.append("duration")
        if ramp_limited:
            reasons.append("ramp")

        eligible = deliverable_kw > 0.0
        if eligible:
            eligible_count += 1
        else:
            for reason in reasons:
                if reason not in failure_reasons_seen:
                    failure_reasons_seen.append(reason)

        deliverable_caps.append(deliverable_kw)
        deliverable_pairs.append((deliverable_kw, asset.availability_prob))
        asset_results.append(
            {
                "asset_id": asset.asset_id,
                "asset_type": asset.asset_type,
                "p_max_kw": asset.p_max_kw,
                "deliverable_kw": deliverable_kw,
                "eligible": eligible,
                "ramp_limited": ramp_limited,
                "bottlenecks": reasons,
                "primary_bottleneck": reasons[0] if reasons else None,
            }
        )

    total_installed_kw = math.fsum(installed_caps)
    deliverable_capacity_kw = math.fsum(deliverable_caps)
    expected_deliverable_kw = math.fsum(cap * prob for cap, prob in deliverable_pairs)
    n_minus_1_kw, n_minus_2_kw = _compute_n_minus_k(deliverable_caps)

    firm_capacity_kw, achieved_conf, method, used_bins, _ = _compute_firm_capacity_core(
        deliverable_pairs,
        alpha=alpha,
        exact_limit=exact_limit,
        quantization_bins=quantization_bins,
    )

    meets_min_bid = firm_capacity_kw >= spec.min_bid_kw
    prequalified = meets_min_bid and firm_capacity_kw > 0.0
    prequalified_capacity_kw = firm_capacity_kw if prequalified else 0.0

    portfolio_bottlenecks: list[str] = []
    if not prequalified:
        if eligible_count == 0:
            for reason in ("latency", "duration", "ramp", "zero_capacity"):
                if reason in failure_reasons_seen:
                    portfolio_bottlenecks.append(reason)
        if not meets_min_bid or firm_capacity_kw <= 0.0:
            if deliverable_capacity_kw >= spec.min_bid_kw > firm_capacity_kw:
                portfolio_bottlenecks.append("reliability")
            portfolio_bottlenecks.append("bid_size")

    return {
        "product": spec.name,
        "spec": {
            "max_response_time_s": spec.max_response_time_s,
            "full_activation_time_s": spec.full_activation_time_s,
            "min_duration_hours": spec.min_duration_hours,
            "min_bid_kw": spec.min_bid_kw,
        },
        "method": method,
        "quantization_bins": used_bins,
        "total_installed_kw": total_installed_kw,
        "deliverable_capacity_kw": deliverable_capacity_kw,
        "expected_deliverable_kw": expected_deliverable_kw,
        "firm_capacity_kw": firm_capacity_kw,
        "achieved_confidence": achieved_conf,
        "n_minus_1_kw": n_minus_1_kw,
        "n_minus_2_kw": n_minus_2_kw,
        "min_bid_kw": spec.min_bid_kw,
        "meets_min_bid": meets_min_bid,
        "prequalified": prequalified,
        "prequalified_capacity_kw": prequalified_capacity_kw,
        "eligible_asset_count": eligible_count,
        "ineligible_asset_count": len(assets) - eligible_count,
        "bottlenecks": portfolio_bottlenecks,
        "primary_bottleneck": portfolio_bottlenecks[0]
        if portfolio_bottlenecks
        else None,
        "asset_results": asset_results,
    }


def screen_entsoe_prequalification(
    assets: Sequence[Mapping[str, Any]],
    *,
    confidence_level: float = _DEFAULT_CONFIDENCE_LEVEL,
    product_specs: Mapping[str, Mapping[str, Any]] | None = None,
    exact_limit: int = _DEFAULT_EXACT_ENUMERATION_LIMIT,
    quantization_bins: int = _DEFAULT_QUANTIZATION_BINS,
) -> dict[str, Any]:
    """Screen a DER portfolio against ENTSO-E FCR / aFRR / mFRR prequalification gates.

    Args:
        assets: Non-empty sequence of DER asset dicts.
        confidence_level: Required delivery reliability ``alpha`` in ``(0, 1)``.
        product_specs: Optional per-product spec overrides (partial overrides of
            ``fcr``/``afrr``/``mfrr`` or full custom product definitions).
        exact_limit: Exact convolution threshold for stochastic assets.
        quantization_bins: Integer grid resolution for conservative floor-DP.

    Returns:
        Dict containing per-product prequalification results, list of
        prequalified products, and maximum prequalified capacity (kW).
    """
    parsed = _parse_assets(assets)
    alpha = _validate_confidence_level(confidence_level)
    limit = _require_int(exact_limit, "exact_limit", minimum=0)
    bins = _require_int(quantization_bins, "quantization_bins", minimum=1)
    specs = _parse_product_specs(product_specs)

    products_out: dict[str, dict[str, Any]] = {}
    prequalified_products: list[str] = []
    max_preq_kw = 0.0

    for spec in specs:
        res = _screen_single_product(
            parsed,
            spec,
            alpha=alpha,
            exact_limit=limit,
            quantization_bins=bins,
        )
        products_out[spec.name] = res
        if res["prequalified"]:
            prequalified_products.append(spec.name)
            if res["prequalified_capacity_kw"] > max_preq_kw:
                max_preq_kw = res["prequalified_capacity_kw"]

    return {
        "confidence_level": alpha,
        "asset_count": len(parsed),
        "products": products_out,
        "prequalified_products": prequalified_products,
        "max_prequalified_capacity_kw": max_preq_kw,
    }


# ---------------------------------------------------------------------------
# Pillar 3: Merit-Order VPP Activation Dispatch & Financial Settlement
# ---------------------------------------------------------------------------
def _clip_step_allocations_to_request(
    step_alloc: list[float],
    request_kw: float,
) -> tuple[float, float]:
    """Ensure ``math.fsum(step_alloc) <= request_kw`` and return ``(delivered, shortfall)``."""
    delivered = math.fsum(step_alloc)
    if delivered > request_kw:
        excess = delivered - request_kw
        # Trim numerical overshoot from the largest active allocation(s).
        indices = sorted(
            range(len(step_alloc)),
            key=lambda idx: step_alloc[idx],
            reverse=True,
        )
        for idx in indices:
            if excess <= 0.0:
                break
            trim = min(step_alloc[idx], excess)
            step_alloc[idx] -= trim
            excess -= trim
        delivered = math.fsum(step_alloc)
    shortfall = max(0.0, request_kw - delivered)
    return delivered, shortfall


def _evaluate_event_metrics(
    alloc: list[list[float]],
    event_requests: Sequence[float],
    event_penalties: Sequence[float],
    costs: Sequence[float],
    step_hours: float,
) -> _EventDispatch:
    n_assets = len(alloc)
    event_len = len(event_requests)
    step_delivered: list[float] = []
    step_shortfall: list[float] = []
    step_del_kwh: list[float] = []
    step_short_kwh: list[float] = []
    step_cost_eur: list[float] = []
    step_pen_eur: list[float] = []

    for local_t in range(event_len):
        step_vec = [alloc[i][local_t] for i in range(n_assets)]
        del_kw, short_kw = _clip_step_allocations_to_request(
            step_vec, event_requests[local_t]
        )
        for i in range(n_assets):
            alloc[i][local_t] = step_vec[i]
        step_delivered.append(del_kw)
        step_shortfall.append(short_kw)
        del_kwh = del_kw * step_hours
        short_kwh = short_kw * step_hours
        step_del_kwh.append(del_kwh)
        step_short_kwh.append(short_kwh)
        step_cost_eur.append(
            math.fsum(step_vec[i] * step_hours * costs[i] for i in range(n_assets))
        )
        step_pen_eur.append(short_kwh * event_penalties[local_t])

    delivered_kwh = math.fsum(step_del_kwh)
    shortfall_kwh = math.fsum(step_short_kwh)
    activation_cost_eur = math.fsum(step_cost_eur)
    penalty_eur = math.fsum(step_pen_eur)
    total_cost_and_penalty_eur = math.fsum([activation_cost_eur, penalty_eur])

    return _EventDispatch(
        alloc=alloc,
        step_delivered_kw=step_delivered,
        step_shortfall_kw=step_shortfall,
        delivered_kwh=delivered_kwh,
        shortfall_kwh=shortfall_kwh,
        activation_cost_eur=activation_cost_eur,
        penalty_eur=penalty_eur,
        total_cost_and_penalty_eur=total_cost_and_penalty_eur,
    )


def _simulate_event_stepwise(
    *,
    mode: str,
    event_requests: Sequence[float],
    event_avail_caps: Sequence[Sequence[float]],
    event_penalties: Sequence[float],
    ramp_steps_kw: Sequence[float],
    max_energies_kwh: Sequence[float],
    costs: Sequence[float],
    merit_order_indices: Sequence[int],
    step_hours: float,
    enforce_ramp_limits: bool,
    enforce_energy_limits: bool,
) -> _EventDispatch:
    """Simulate one contiguous activation event via ``pro_rata`` or myopic ``merit``."""
    n_assets = len(costs)
    event_len = len(event_requests)
    alloc: list[list[float]] = [[0.0] * event_len for _ in range(n_assets)]
    prev_kw: list[float] = [0.0] * n_assets
    rem_energy_kwh: list[float] = list(max_energies_kwh)

    for local_t in range(event_len):
        req_kw = event_requests[local_t]
        uppers: list[float] = [0.0] * n_assets
        lowers: list[float] = [0.0] * n_assets

        for i in range(n_assets):
            cap = event_avail_caps[i][local_t]
            if enforce_ramp_limits:
                cap = min(cap, prev_kw[i] + ramp_steps_kw[i])
            if enforce_energy_limits:
                cap = min(cap, max(0.0, rem_energy_kwh[i] / step_hours))
            cap = max(0.0, cap)
            uppers[i] = cap
            if enforce_ramp_limits and local_t > 0:
                lowers[i] = min(cap, max(0.0, prev_kw[i] - ramp_steps_kw[i]))

        sum_lowers = math.fsum(lowers)
        step_vec: list[float] = [0.0] * n_assets
        if sum_lowers > req_kw and sum_lowers > 0.0:
            scale = req_kw / sum_lowers
            for i in range(n_assets):
                step_vec[i] = lowers[i] * scale
        else:
            for i in range(n_assets):
                step_vec[i] = lowers[i]
            rem_req = max(0.0, req_kw - sum_lowers)
            if rem_req > 0.0:
                if mode == "pro_rata":
                    headrooms = [
                        max(0.0, uppers[i] - lowers[i]) for i in range(n_assets)
                    ]
                    sum_headroom = math.fsum(headrooms)
                    if sum_headroom > 0.0:
                        ratio = min(1.0, rem_req / sum_headroom)
                        for i in range(n_assets):
                            step_vec[i] = min(
                                uppers[i], step_vec[i] + headrooms[i] * ratio
                            )
                else:
                    for i in merit_order_indices:
                        if rem_req <= 0.0:
                            break
                        headroom = max(0.0, uppers[i] - step_vec[i])
                        if headroom > 0.0:
                            add = min(headroom, rem_req)
                            step_vec[i] += add
                            rem_req = max(0.0, rem_req - add)

        _clip_step_allocations_to_request(step_vec, req_kw)
        for i in range(n_assets):
            out_kw = step_vec[i]
            alloc[i][local_t] = out_kw
            prev_kw[i] = out_kw
            if enforce_energy_limits:
                rem_energy_kwh[i] = max(0.0, rem_energy_kwh[i] - out_kw * step_hours)

    return _evaluate_event_metrics(
        alloc, event_requests, event_penalties, costs, step_hours
    )


def _refine_merit_from_prorata(
    prorata: _EventDispatch,
    *,
    event_requests: Sequence[float],
    event_avail_caps: Sequence[Sequence[float]],
    event_penalties: Sequence[float],
    ramp_steps_kw: Sequence[float],
    max_energies_kwh: Sequence[float],
    costs: Sequence[float],
    merit_order_indices: Sequence[int],
    step_hours: float,
    enforce_ramp_limits: bool,
    enforce_energy_limits: bool,
) -> _EventDispatch:
    """Cost-improving feasible merit reallocation seeded from the pro-rata schedule.

    Preserves exact per-step delivered power (and therefore shortfall), all
    per-step availability limits, inter-step ramp limits across both neighbors,
    and per-event energy duration budgets, while monotonically shifting load
    from higher-cost donors to lower-cost receivers.
    """
    n_assets = len(costs)
    event_len = len(event_requests)
    alloc: list[list[float]] = [list(row) for row in prorata.alloc]
    used_energy_kwh: list[float] = [
        math.fsum(alloc[i][t] * step_hours for t in range(event_len))
        for i in range(n_assets)
    ]
    rem_energy_kwh: list[float] = [
        max(0.0, max_energies_kwh[i] - used_energy_kwh[i]) for i in range(n_assets)
    ]

    for sweep in range(_MAX_REALLOCATION_SWEEPS):
        step_order = (
            range(event_len) if sweep % 2 == 0 else range(event_len - 1, -1, -1)
        )
        moved_in_sweep = 0.0
        for local_t in step_order:
            lo_ptr = 0
            hi_ptr = n_assets - 1
            while lo_ptr < hi_ptr:
                recv = merit_order_indices[lo_ptr]
                donor = merit_order_indices[hi_ptr]
                if costs[recv] >= costs[donor]:
                    break

                # Receiver feasible upward headroom respecting capacity, ramp & energy.
                max_recv = event_avail_caps[recv][local_t]
                if enforce_ramp_limits:
                    prev_recv = alloc[recv][local_t - 1] if local_t > 0 else 0.0
                    max_recv = min(max_recv, prev_recv + ramp_steps_kw[recv])
                    if local_t + 1 < event_len:
                        max_recv = min(
                            max_recv, alloc[recv][local_t + 1] + ramp_steps_kw[recv]
                        )
                can_add = max(0.0, max_recv - alloc[recv][local_t])
                if enforce_energy_limits:
                    can_add = min(can_add, max(0.0, rem_energy_kwh[recv] / step_hours))

                if can_add <= 1e-12:
                    lo_ptr += 1
                    continue

                # Donor feasible downward release respecting non-negativity & ramp.
                min_donor = 0.0
                if enforce_ramp_limits:
                    if local_t > 0:
                        min_donor = max(
                            min_donor, alloc[donor][local_t - 1] - ramp_steps_kw[donor]
                        )
                    if local_t + 1 < event_len:
                        min_donor = max(
                            min_donor, alloc[donor][local_t + 1] - ramp_steps_kw[donor]
                        )
                can_sub = max(0.0, alloc[donor][local_t] - min_donor)

                if can_sub <= 1e-12:
                    hi_ptr -= 1
                    continue

                shift = min(can_add, can_sub)
                alloc[recv][local_t] += shift
                alloc[donor][local_t] -= shift
                if enforce_energy_limits:
                    shift_kwh = shift * step_hours
                    rem_energy_kwh[recv] = max(0.0, rem_energy_kwh[recv] - shift_kwh)
                    rem_energy_kwh[donor] = min(
                        max_energies_kwh[donor], rem_energy_kwh[donor] + shift_kwh
                    )
                moved_in_sweep += shift

                if can_add <= can_sub + 1e-12:
                    lo_ptr += 1
                if can_sub <= can_add + 1e-12:
                    hi_ptr -= 1

        if moved_in_sweep <= 1e-12:
            break

    return _evaluate_event_metrics(
        alloc, event_requests, event_penalties, costs, step_hours
    )


def _assemble_strategy_report(
    *,
    assets: Sequence[_DERAsset],
    requests: Sequence[float],
    alloc_full: Sequence[Sequence[float]],
    step_delivered_kw: Sequence[float],
    step_shortfall_kw: Sequence[float],
    cap_prices: Sequence[float],
    act_prices: Sequence[float],
    penalties: Sequence[float],
    contracted_capacity_kw: float,
    step_hours: float,
    requested_energy_kwh: float,
    include_timeseries: bool,
) -> dict[str, Any]:
    n_steps = len(requests)
    n_assets = len(assets)

    step_del_kwh = [step_delivered_kw[t] * step_hours for t in range(n_steps)]
    step_short_kwh = [step_shortfall_kw[t] * step_hours for t in range(n_steps)]
    step_cap_rev = [
        contracted_capacity_kw * step_hours * cap_prices[t] for t in range(n_steps)
    ]
    step_act_rev = [step_del_kwh[t] * act_prices[t] for t in range(n_steps)]
    step_pen = [step_short_kwh[t] * penalties[t] for t in range(n_steps)]

    per_asset_delivered_kwh: dict[str, float] = {}
    per_asset_activation_cost_eur: dict[str, float] = {}
    asset_cost_terms: list[float] = []
    asset_co2_terms: list[float] = []
    for i, asset in enumerate(assets):
        asset_kwh = math.fsum(alloc_full[i][t] * step_hours for t in range(n_steps))
        asset_cost = asset_kwh * asset.marginal_activation_cost_eur_per_kwh
        asset_co2 = asset_kwh * asset.co2_kg_per_kwh
        per_asset_delivered_kwh[asset.asset_id] = asset_kwh
        per_asset_activation_cost_eur[asset.asset_id] = asset_cost
        asset_cost_terms.append(asset_cost)
        asset_co2_terms.append(asset_co2)

    delivered_energy_kwh = math.fsum(step_del_kwh)
    shortfall_energy_kwh = math.fsum(step_short_kwh)
    capacity_revenue_eur = math.fsum(step_cap_rev)
    activation_revenue_eur = math.fsum(step_act_rev)
    activation_cost_eur = math.fsum(asset_cost_terms)
    non_delivery_penalty_eur = math.fsum(step_pen)
    total_cost_and_penalty_eur = math.fsum(
        [activation_cost_eur, non_delivery_penalty_eur]
    )
    net_profit_eur = math.fsum(
        [
            capacity_revenue_eur,
            activation_revenue_eur,
            -activation_cost_eur,
            -non_delivery_penalty_eur,
        ]
    )
    co2_emissions_kg = math.fsum(asset_co2_terms)
    delivery_rate = (
        delivered_energy_kwh / requested_energy_kwh
        if requested_energy_kwh > 0.0
        else 1.0
    )

    max_conservation_error_kw = 0.0
    for t in range(n_steps):
        step_sum = math.fsum(alloc_full[i][t] for i in range(n_assets))
        err = abs((step_sum + step_shortfall_kw[t]) - requests[t])
        if err > max_conservation_error_kw:
            max_conservation_error_kw = err

    report: dict[str, Any] = {
        "delivered_energy_kwh": delivered_energy_kwh,
        "shortfall_energy_kwh": shortfall_energy_kwh,
        "delivery_rate": delivery_rate,
        "capacity_revenue_eur": capacity_revenue_eur,
        "activation_revenue_eur": activation_revenue_eur,
        "activation_cost_eur": activation_cost_eur,
        "non_delivery_penalty_eur": non_delivery_penalty_eur,
        "total_cost_and_penalty_eur": total_cost_and_penalty_eur,
        "net_profit_eur": net_profit_eur,
        "co2_emissions_kg": co2_emissions_kg,
        "max_conservation_error_kw": max_conservation_error_kw,
        "per_asset_delivered_kwh": per_asset_delivered_kwh,
        "per_asset_activation_cost_eur": per_asset_activation_cost_eur,
    }
    if include_timeseries:
        report["delivered_kw"] = list(step_delivered_kw)
        report["shortfall_kw"] = list(step_shortfall_kw)
        report["asset_delivered_kw"] = {
            assets[i].asset_id: list(alloc_full[i]) for i in range(n_assets)
        }
    return report


def dispatch_vpp_activation(
    assets: Sequence[Mapping[str, Any]],
    activation_request_kw: Sequence[float],
    *,
    step_hours: float = _DEFAULT_STEP_HOURS,
    availability_multipliers: Mapping[str, Sequence[float]] | None = None,
    activation_price_eur_per_kwh: float | Sequence[float] = 0.0,
    capacity_price_eur_per_kw_h: float | Sequence[float] = 0.0,
    penalty_eur_per_kwh: float | Sequence[float] = 0.0,
    contracted_capacity_kw: float | None = None,
    confidence_level: float = _DEFAULT_CONFIDENCE_LEVEL,
    enforce_ramp_limits: bool = True,
    enforce_energy_limits: bool = True,
    include_timeseries: bool = True,
) -> dict[str, Any]:
    """Dispatch VPP portfolio activations (merit-order vs pro-rata) and settle revenues.

    Args:
        assets: Non-empty sequence of DER asset dicts.
        activation_request_kw: Non-empty non-negative activation request profile (kW).
        step_hours: Timestep duration in hours (must be > 0, e.g. 1.0 or 0.25).
        availability_multipliers: Optional mapping of ``asset_id -> sequence`` of
            per-step availability factors in ``[0, 1]`` matching profile length.
        activation_price_eur_per_kwh: Scalar or per-step activation payment (EUR/kWh).
        capacity_price_eur_per_kw_h: Scalar or per-step capacity payment (EUR/kW/h >= 0).
        penalty_eur_per_kwh: Scalar or per-step non-delivery penalty (EUR/kWh >= 0).
        contracted_capacity_kw: Contracted capacity (kW >= 0). Defaults to portfolio
            probabilistic firm capacity at ``confidence_level`` if ``None``.
        confidence_level: Reliability level in ``(0, 1)`` used when deriving
            default ``contracted_capacity_kw``.
        enforce_ramp_limits: Whether to enforce inter-step ramp limits.
        enforce_energy_limits: Whether to enforce per-event duration budgets.
        include_timeseries: Include per-step dispatch series in output dicts.

    Returns:
        Dict with ``merit_order``, ``pro_rata``, ``comparison``, and horizon metadata.
    """
    parsed = _parse_assets(assets)
    dt = _require_positive_float(step_hours, "step_hours")
    _require_bool(enforce_ramp_limits, "enforce_ramp_limits")
    _require_bool(enforce_energy_limits, "enforce_energy_limits")
    _require_bool(include_timeseries, "include_timeseries")

    if isinstance(activation_request_kw, (str, bytes)) or not isinstance(
        activation_request_kw, Sequence
    ):
        raise ValueError("activation_request_kw must be a non-empty sequence of floats")
    n_steps = len(activation_request_kw)
    if n_steps == 0:
        raise ValueError("activation_request_kw must be non-empty")

    requests = [
        _require_non_negative_float(v, f"activation_request_kw[{idx}]")
        for idx, v in enumerate(activation_request_kw)
    ]

    asset_id_to_idx = {asset.asset_id: idx for idx, asset in enumerate(parsed)}
    n_assets = len(parsed)
    avail_caps: list[list[float]] = [[asset.p_max_kw] * n_steps for asset in parsed]

    if availability_multipliers is not None:
        if not isinstance(availability_multipliers, Mapping):
            raise ValueError(
                "availability_multipliers must be a mapping of asset_id -> sequence"
            )
        for aid, mult_seq in availability_multipliers.items():
            if aid not in asset_id_to_idx:
                raise ValueError(
                    f"availability_multipliers contains unknown asset_id: {aid!r}"
                )
            if isinstance(mult_seq, (str, bytes)) or not isinstance(mult_seq, Sequence):
                raise ValueError(
                    f"availability_multipliers[{aid!r}] must be a sequence"
                )
            if len(mult_seq) != n_steps:
                raise ValueError(
                    f"availability_multipliers[{aid!r}] length ({len(mult_seq)}) "
                    f"must match activation_request_kw length ({n_steps})"
                )
            idx = asset_id_to_idx[aid]
            p_max = parsed[idx].p_max_kw
            caps_row: list[float] = []
            for t, raw_m in enumerate(mult_seq):
                mult = _require_finite_float(
                    raw_m, f"availability_multipliers[{aid!r}][{t}]"
                )
                if not (0.0 <= mult <= 1.0):
                    raise ValueError(
                        f"availability_multipliers[{aid!r}][{t}] must be in [0, 1], "
                        f"got {mult}"
                    )
                caps_row.append(p_max * mult)
            avail_caps[idx] = caps_row

    act_prices = _parse_series_or_scalar(
        activation_price_eur_per_kwh,
        n_steps,
        "activation_price_eur_per_kwh",
        non_negative=False,
    )
    cap_prices = _parse_series_or_scalar(
        capacity_price_eur_per_kw_h,
        n_steps,
        "capacity_price_eur_per_kw_h",
        non_negative=True,
    )
    penalties = _parse_series_or_scalar(
        penalty_eur_per_kwh,
        n_steps,
        "penalty_eur_per_kwh",
        non_negative=True,
    )

    if contracted_capacity_kw is None:
        alpha = _validate_confidence_level(confidence_level)
        contracted_kw, _, _, _, _ = _compute_firm_capacity_core(
            [(a.p_max_kw, a.availability_prob) for a in parsed],
            alpha=alpha,
            exact_limit=_DEFAULT_EXACT_ENUMERATION_LIMIT,
            quantization_bins=_DEFAULT_QUANTIZATION_BINS,
        )
    else:
        contracted_kw = _require_non_negative_float(
            contracted_capacity_kw, "contracted_capacity_kw"
        )

    ramp_steps_kw = [a.ramp_kw_per_min * dt * 60.0 for a in parsed]
    max_energies_kwh = [a.p_max_kw * a.max_duration_hours for a in parsed]
    costs = [a.marginal_activation_cost_eur_per_kwh for a in parsed]
    merit_order_indices = sorted(
        range(n_assets),
        key=lambda i: (
            parsed[i].marginal_activation_cost_eur_per_kwh,
            parsed[i].co2_kg_per_kwh,
            parsed[i].asset_id,
        ),
    )

    # Identify maximal contiguous activation events (requests[t] > 0.0).
    # Idle steps (requests[t] == 0.0) reset ramp state and recover energy budgets.
    events: list[tuple[int, int]] = []
    t = 0
    while t < n_steps:
        if requests[t] > 0.0:
            start = t
            while t < n_steps and requests[t] > 0.0:
                t += 1
            events.append((start, t))
        else:
            t += 1

    merit_alloc_full: list[list[float]] = [[0.0] * n_steps for _ in range(n_assets)]
    prorata_alloc_full: list[list[float]] = [[0.0] * n_steps for _ in range(n_assets)]
    merit_del_full: list[float] = [0.0] * n_steps
    merit_short_full: list[float] = [0.0] * n_steps
    prorata_del_full: list[float] = [0.0] * n_steps
    prorata_short_full: list[float] = [0.0] * n_steps

    for start, end in events:
        ev_requests = requests[start:end]
        ev_penalties = penalties[start:end]
        ev_avail = [avail_caps[i][start:end] for i in range(n_assets)]

        pr_ev = _simulate_event_stepwise(
            mode="pro_rata",
            event_requests=ev_requests,
            event_avail_caps=ev_avail,
            event_penalties=ev_penalties,
            ramp_steps_kw=ramp_steps_kw,
            max_energies_kwh=max_energies_kwh,
            costs=costs,
            merit_order_indices=merit_order_indices,
            step_hours=dt,
            enforce_ramp_limits=enforce_ramp_limits,
            enforce_energy_limits=enforce_energy_limits,
        )
        mo_ev = _simulate_event_stepwise(
            mode="merit",
            event_requests=ev_requests,
            event_avail_caps=ev_avail,
            event_penalties=ev_penalties,
            ramp_steps_kw=ramp_steps_kw,
            max_energies_kwh=max_energies_kwh,
            costs=costs,
            merit_order_indices=merit_order_indices,
            step_hours=dt,
            enforce_ramp_limits=enforce_ramp_limits,
            enforce_energy_limits=enforce_energy_limits,
        )

        # Guarantee merit-order never loses to pro-rata on shortfall, activation
        # cost, or total cost+penalty due to myopic ramp/energy coupling traps.
        e_tol = _tol(max(pr_ev.delivered_kwh + pr_ev.shortfall_kwh, 1.0))
        c_tol = _tol(
            max(abs(pr_ev.activation_cost_eur), abs(mo_ev.activation_cost_eur), 1.0)
        )
        tot_tol = _tol(
            max(
                abs(pr_ev.total_cost_and_penalty_eur),
                abs(mo_ev.total_cost_and_penalty_eur),
                1.0,
            )
        )
        if (
            mo_ev.shortfall_kwh > pr_ev.shortfall_kwh + e_tol
            or mo_ev.activation_cost_eur > pr_ev.activation_cost_eur + c_tol
            or mo_ev.total_cost_and_penalty_eur
            > pr_ev.total_cost_and_penalty_eur + tot_tol
        ):
            mo_ev = _refine_merit_from_prorata(
                pr_ev,
                event_requests=ev_requests,
                event_avail_caps=ev_avail,
                event_penalties=ev_penalties,
                ramp_steps_kw=ramp_steps_kw,
                max_energies_kwh=max_energies_kwh,
                costs=costs,
                merit_order_indices=merit_order_indices,
                step_hours=dt,
                enforce_ramp_limits=enforce_ramp_limits,
                enforce_energy_limits=enforce_energy_limits,
            )

        for i in range(n_assets):
            merit_alloc_full[i][start:end] = mo_ev.alloc[i]
            prorata_alloc_full[i][start:end] = pr_ev.alloc[i]
        merit_del_full[start:end] = mo_ev.step_delivered_kw
        merit_short_full[start:end] = mo_ev.step_shortfall_kw
        prorata_del_full[start:end] = pr_ev.step_delivered_kw
        prorata_short_full[start:end] = pr_ev.step_shortfall_kw

    requested_energy_kwh = math.fsum(req * dt for req in requests)
    horizon_hours = math.fsum([dt] * n_steps)

    merit_report = _assemble_strategy_report(
        assets=parsed,
        requests=requests,
        alloc_full=merit_alloc_full,
        step_delivered_kw=merit_del_full,
        step_shortfall_kw=merit_short_full,
        cap_prices=cap_prices,
        act_prices=act_prices,
        penalties=penalties,
        contracted_capacity_kw=contracted_kw,
        step_hours=dt,
        requested_energy_kwh=requested_energy_kwh,
        include_timeseries=include_timeseries,
    )
    prorata_report = _assemble_strategy_report(
        assets=parsed,
        requests=requests,
        alloc_full=prorata_alloc_full,
        step_delivered_kw=prorata_del_full,
        step_shortfall_kw=prorata_short_full,
        cap_prices=cap_prices,
        act_prices=act_prices,
        penalties=penalties,
        contracted_capacity_kw=contracted_kw,
        step_hours=dt,
        requested_energy_kwh=requested_energy_kwh,
        include_timeseries=include_timeseries,
    )

    comparison = {
        "activation_cost_savings_eur": prorata_report["activation_cost_eur"]
        - merit_report["activation_cost_eur"],
        "shortfall_reduction_kwh": prorata_report["shortfall_energy_kwh"]
        - merit_report["shortfall_energy_kwh"],
        "total_cost_and_penalty_savings_eur": prorata_report[
            "total_cost_and_penalty_eur"
        ]
        - merit_report["total_cost_and_penalty_eur"],
        "net_profit_gain_eur": merit_report["net_profit_eur"]
        - prorata_report["net_profit_eur"],
        "co2_delta_kg": merit_report["co2_emissions_kg"]
        - prorata_report["co2_emissions_kg"],
    }

    return {
        "step_count": n_steps,
        "step_hours": dt,
        "horizon_hours": horizon_hours,
        "event_count": len(events),
        "contracted_capacity_kw": contracted_kw,
        "requested_energy_kwh": requested_energy_kwh,
        "merit_order": merit_report,
        "pro_rata": prorata_report,
        "comparison": comparison,
    }


# ---------------------------------------------------------------------------
# Unified dict-in / dict-out entry point
# ---------------------------------------------------------------------------
def evaluate_vpp_portfolio(portfolio_input: Mapping[str, Any]) -> dict[str, Any]:
    """Run firm capacity, ENTSO-E prequalification, and optional activation dispatch.

    Args:
        portfolio_input: Dict containing ``assets`` and optional
            ``confidence_level``, ``exact_limit``, ``quantization_bins``,
            ``product_specs``, and ``activation_request_kw`` (plus dispatch
            parameters ``step_hours``, ``availability_multipliers``,
            ``activation_price_eur_per_kwh``, ``capacity_price_eur_per_kw_h``,
            ``penalty_eur_per_kwh``, ``contracted_capacity_kw``,
            ``enforce_ramp_limits``, ``enforce_energy_limits``,
            ``include_timeseries``).

    Returns:
        Dict with ``firm_capacity``, ``prequalification``, and ``dispatch``
        (``None`` when ``activation_request_kw`` is omitted).
    """
    if not isinstance(portfolio_input, Mapping):
        raise ValueError("portfolio_input must be a mapping")
    if "assets" not in portfolio_input:
        raise ValueError("portfolio_input must contain 'assets'")

    assets = portfolio_input["assets"]
    confidence_level = portfolio_input.get(
        "confidence_level", _DEFAULT_CONFIDENCE_LEVEL
    )
    exact_limit = portfolio_input.get("exact_limit", _DEFAULT_EXACT_ENUMERATION_LIMIT)
    quantization_bins = portfolio_input.get(
        "quantization_bins", _DEFAULT_QUANTIZATION_BINS
    )
    product_specs = portfolio_input.get("product_specs")

    firm_capacity = calculate_portfolio_firm_capacity(
        assets,
        confidence_level=confidence_level,
        exact_limit=exact_limit,
        quantization_bins=quantization_bins,
    )
    prequalification = screen_entsoe_prequalification(
        assets,
        confidence_level=confidence_level,
        product_specs=product_specs,
        exact_limit=exact_limit,
        quantization_bins=quantization_bins,
    )

    dispatch_result: dict[str, Any] | None = None
    if (
        "activation_request_kw" in portfolio_input
        and portfolio_input["activation_request_kw"] is not None
    ):
        dispatch_result = dispatch_vpp_activation(
            assets,
            portfolio_input["activation_request_kw"],
            step_hours=portfolio_input.get("step_hours", _DEFAULT_STEP_HOURS),
            availability_multipliers=portfolio_input.get("availability_multipliers"),
            activation_price_eur_per_kwh=portfolio_input.get(
                "activation_price_eur_per_kwh", 0.0
            ),
            capacity_price_eur_per_kw_h=portfolio_input.get(
                "capacity_price_eur_per_kw_h", 0.0
            ),
            penalty_eur_per_kwh=portfolio_input.get("penalty_eur_per_kwh", 0.0),
            contracted_capacity_kw=portfolio_input.get(
                "contracted_capacity_kw", firm_capacity["firm_capacity_kw"]
            ),
            confidence_level=confidence_level,
            enforce_ramp_limits=portfolio_input.get("enforce_ramp_limits", True),
            enforce_energy_limits=portfolio_input.get("enforce_energy_limits", True),
            include_timeseries=portfolio_input.get("include_timeseries", True),
        )

    return {
        "firm_capacity": firm_capacity,
        "prequalification": prequalification,
        "dispatch": dispatch_result,
    }
