"""ENTSO-E ERAA Resource Adequacy (COPT / LOLE / LOLP / EENS) and Bisected ELCC Engine.

Provides pure, side-effect-free analytical calculation functions for:
1. Exact discrete convolution Capacity Outage Probability Table (COPT) construction
   supporting two-state Forced Outage Rate (FOR) units, multi-state derated outage
   units, unit multiplicities, and mean-preserving MW-step quantization for large fleets.
2. ENTSO-E ERAA reliability metrics: per-MTU LOLP, LOLE (hours), EENS / EUE (MWh),
   expected unserved demand at peak (MW), reserve margin (%), Value of Lost Load
   (VoLL * EENS) risk cost, and compliance against EU Member State reliability standards
   (NL, BE, FR, DE, SE, or custom).
3. Duration-limited BESS sequential adequacy dispatch under both:
   - Exact O(T log T) two-heap Slope Trick EENS minimization (with lazy retention
     scaling, automatic renormalization, and exact gamma == 0 decoupling), and
   - Greedy peak-shaving sequential adequacy dispatch.
4. Exact bisected Effective Load Carrying Capability (ELCC in MW and % nameplate)
   in both LOLE-matched and EENS-matched modes for standalone PV, standalone Wind,
   standalone BESS, dispatchable/firm additions, and hybrid PV + Wind + BESS portfolios,
   including diminishing marginal ELCC penetration curves and portfolio synergy bonuses.

All functions are pure stdlib-only, dict-in / dict-out, never mutate caller inputs,
and use ``math.fsum`` exclusively for floating-point summation.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Public constants & defaults (EU Regulation 2019/943 / ACER / ENTSO-E ERAA)
# ---------------------------------------------------------------------------
EU_LOLE_STANDARDS_HOURS: dict[str, float] = {
    "NL": 4.0,
    "BE": 3.0,
    "FR": 3.0,
    "DE": 2.77,
    "SE": 3.0,
}

_DEFAULT_COUNTRY_CODE: str = "NL"
_DEFAULT_VOLL_EUR_PER_MWH: float = 10_000.0
_DEFAULT_STEP_HOURS: float = 1.0
_HOURS_PER_YEAR: float = 8_760.0
_DEFAULT_ELCC_TOLERANCE_MW: float = 1e-6
_DEFAULT_ELCC_MAX_ITERATIONS: int = 80
_PROBABILITY_SUM_TOL: float = 1e-6
_OUTAGE_KEY_DECIMALS: int = 12
_RENORM_SCALE_MIN: float = 1e-6
_RENORM_SCALE_MAX: float = 1e6
_MIN_COUPLED_RETENTION: float = 1e-300
_HEAP_COMPACT_SLACK: int = 256


# ---------------------------------------------------------------------------
# Internal immutable data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _CompiledCopt:
    total_capacity_mw: float
    expected_outage_mw: float
    expected_available_mw: float
    capacity_step_mw: float | None
    # Sorted by outage_mw ascending (available_mw descending):
    outage_mw: tuple[float, ...]
    available_mw_desc: tuple[float, ...]
    prob_desc: tuple[float, ...]
    cum_prob_tail: tuple[float, ...]
    # Sorted by available_mw ascending (for O(log M) LOLP & EENS lookup and PWL e(L)):
    available_mw_asc: tuple[float, ...]
    prob_asc: tuple[float, ...]
    cum_prob_prefix: tuple[float, ...]
    cum_cap_exp_prefix: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class _ParsedBess:
    power_mw: float
    charge_power_mw: float
    discharge_power_mw: float
    energy_mwh: float
    duration_hours: float
    charge_efficiency: float
    discharge_efficiency: float
    retention_per_step: float
    min_soc_mwh: float
    initial_soc_mwh: float
    final_min_soc_mwh: float
    peak_shaving_threshold_mw: float | None


# ---------------------------------------------------------------------------
# Pure stdlib binary search helpers (avoids extra imports)
# ---------------------------------------------------------------------------
def _bisect_left(values: Sequence[float], target: float) -> int:
    lo = 0
    hi = len(values)
    while lo < hi:
        mid = (lo + hi) // 2
        if values[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _bisect_right(values: Sequence[float], target: float) -> int:
    lo = 0
    hi = len(values)
    while lo < hi:
        mid = (lo + hi) // 2
        if target < values[mid]:
            hi = mid
        else:
            lo = mid + 1
    return lo


# ---------------------------------------------------------------------------
# Strict input validation helpers
# ---------------------------------------------------------------------------
def _require_mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"'{name}' must be a mapping")
    return value


def _require_float(
    value: object,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"'{name}' must be a finite real number, not {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"'{name}' must be finite, got {out}")
    if min_value is not None:
        if strict_min and out <= min_value:
            raise ValueError(f"'{name}' must be > {min_value}, got {out}")
        if not strict_min and out < min_value:
            raise ValueError(f"'{name}' must be >= {min_value}, got {out}")
    if max_value is not None:
        if strict_max and out >= max_value:
            raise ValueError(f"'{name}' must be < {max_value}, got {out}")
        if not strict_max and out > max_value:
            raise ValueError(f"'{name}' must be <= {max_value}, got {out}")
    return out


def _require_int(
    value: object,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"'{name}' must be an integer, not {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}, got {value}")
    return value


def _require_bool(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"'{name}' must be a bool, not {type(value).__name__}")
    return value


def _require_float_sequence(
    value: object,
    name: str,
    *,
    non_empty: bool = True,
    expected_length: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Sequence
    ):
        raise TypeError(f"'{name}' must be a sequence of finite real numbers")
    if non_empty and len(value) == 0:
        raise ValueError(f"'{name}' must be non-empty")
    if expected_length is not None and len(value) != expected_length:
        raise ValueError(
            f"'{name}' length ({len(value)}) must match expected length ({expected_length})"
        )
    return tuple(
        _require_float(
            item,
            f"{name}[{idx}]",
            min_value=min_value,
            max_value=max_value,
            strict_min=strict_min,
        )
        for idx, item in enumerate(value)
    )


def _require_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{name}' must be a non-empty string")
    return value


# ---------------------------------------------------------------------------
# COPT construction & lookup
# ---------------------------------------------------------------------------
def _parse_unit_states(
    unit_raw: object, idx: int
) -> tuple[float, int, tuple[tuple[float, float], ...]]:
    unit = _require_mapping(unit_raw, f"units[{idx}]")
    capacity_mw = _require_float(
        unit.get("capacity_mw"),
        f"units[{idx}].capacity_mw",
        min_value=0.0,
        strict_min=True,
    )
    count = _require_int(unit.get("count", 1), f"units[{idx}].count", min_value=1)

    has_states = "outage_states" in unit and unit["outage_states"] is not None
    has_for = "forced_outage_rate" in unit and unit["forced_outage_rate"] is not None

    if has_states and has_for:
        raise ValueError(
            f"units[{idx}] must specify either 'forced_outage_rate' or "
            "'outage_states', not both"
        )
    if not has_states and not has_for:
        raise ValueError(
            f"units[{idx}] must specify 'forced_outage_rate' or 'outage_states'"
        )

    if has_states:
        raw_states = unit["outage_states"]
        if isinstance(raw_states, (str, bytes, bytearray, Mapping)) or not isinstance(
            raw_states, Sequence
        ):
            raise TypeError(f"units[{idx}].outage_states must be a sequence")
        if len(raw_states) == 0:
            raise ValueError(f"units[{idx}].outage_states must be non-empty")

        merged: dict[float, list[float]] = {}
        all_probs: list[float] = []
        for s_idx, s_raw in enumerate(raw_states):
            st = _require_mapping(s_raw, f"units[{idx}].outage_states[{s_idx}]")
            out_mw = _require_float(
                st.get("outage_mw"),
                f"units[{idx}].outage_states[{s_idx}].outage_mw",
                min_value=0.0,
                max_value=capacity_mw,
            )
            prob = _require_float(
                st.get("probability"),
                f"units[{idx}].outage_states[{s_idx}].probability",
                min_value=0.0,
                max_value=1.0,
            )
            all_probs.append(prob)
            key = round(out_mw, _OUTAGE_KEY_DECIMALS)
            if key == 0.0:
                key = 0.0
            merged.setdefault(key, []).append(prob)

        total_p = math.fsum(all_probs)
        if abs(total_p - 1.0) > _PROBABILITY_SUM_TOL:
            raise ValueError(
                f"units[{idx}].outage_states probabilities must sum to 1.0 "
                f"(within {_PROBABILITY_SUM_TOL}), got {total_p}"
            )
        states_list: list[tuple[float, float]] = []
        for out_k in sorted(merged):
            p_k = math.fsum(merged[out_k]) / total_p
            if p_k > 0.0:
                states_list.append((out_k, p_k))
        return capacity_mw, count, tuple(states_list)

    for_rate = _require_float(
        unit.get("forced_outage_rate"),
        f"units[{idx}].forced_outage_rate",
        min_value=0.0,
        max_value=1.0,
    )
    two_state: list[tuple[float, float]] = []
    if 1.0 - for_rate > 0.0:
        two_state.append((0.0, 1.0 - for_rate))
    if for_rate > 0.0:
        two_state.append((round(capacity_mw, _OUTAGE_KEY_DECIMALS), for_rate))
    return capacity_mw, count, tuple(two_state)


def _convolve_exact_sparse(
    dist: dict[float, float], unit_states: tuple[tuple[float, float], ...]
) -> dict[float, float]:
    accum: dict[float, list[float]] = {}
    for prev_out, prev_p in dist.items():
        if prev_p == 0.0:
            continue
        for state_out, state_p in unit_states:
            if state_p == 0.0:
                continue
            key = round(prev_out + state_out, _OUTAGE_KEY_DECIMALS)
            if key == 0.0:
                key = 0.0
            accum.setdefault(key, []).append(prev_p * state_p)
    return {k: math.fsum(ps) for k, ps in accum.items()}


def _quantize_unit_states(
    unit_states: tuple[tuple[float, float], ...], step_mw: float
) -> tuple[tuple[int, float], ...]:
    bins: dict[int, list[float]] = {}
    for out_mw, prob in unit_states:
        if prob <= 0.0:
            continue
        ratio = out_mw / step_mw
        lo_bin = math.floor(ratio)
        frac = ratio - lo_bin
        if frac <= 1e-12:
            bins.setdefault(lo_bin, []).append(prob)
        elif 1.0 - frac <= 1e-12:
            bins.setdefault(lo_bin + 1, []).append(prob)
        else:
            bins.setdefault(lo_bin, []).append((1.0 - frac) * prob)
            bins.setdefault(lo_bin + 1, []).append(frac * prob)
    return tuple((k, math.fsum(ps)) for k, ps in sorted(bins.items()))


def _convolve_quantized_dense(
    probs: list[float], q_states: tuple[tuple[int, float], ...]
) -> list[float]:
    max_dk = max(dk for dk, _ in q_states)
    prev_len = len(probs)
    new_len = prev_len + max_dk
    nxt: list[float] = [0.0] * new_len
    for j in range(new_len):
        terms = [probs[j - dk] * p for dk, p in q_states if 0 <= j - dk < prev_len]
        if terms:
            nxt[j] = math.fsum(terms)
    return nxt


def _compile_copt_from_dist(
    dist: Mapping[float, float],
    total_capacity_mw: float,
    capacity_step_mw: float | None,
    min_probability: float,
) -> _CompiledCopt:
    filtered_items = [
        (out_mw, p) for out_mw, p in sorted(dist.items()) if p > min_probability
    ]
    if not filtered_items:
        # Fallback: keep maximum-probability state if aggressive pruning removed all.
        best_out, best_p = max(dist.items(), key=lambda kv: kv[1])
        filtered_items = [(best_out, best_p)]

    raw_prob_sum = math.fsum(p for _, p in filtered_items)
    if raw_prob_sum <= 0.0:
        raise ValueError("COPT probability distribution sums to zero")

    outage_list: list[float] = []
    avail_desc_list: list[float] = []
    prob_desc_list: list[float] = []
    for out_mw, p in filtered_items:
        clamped_out = min(max(out_mw, 0.0), total_capacity_mw)
        avail = max(0.0, total_capacity_mw - clamped_out)
        outage_list.append(clamped_out)
        avail_desc_list.append(avail)
        prob_desc_list.append(p / raw_prob_sum)

    # Merge any duplicate clamped outage keys (rare edge case near total_capacity_mw).
    merged_out: dict[float, list[float]] = {}
    for out_mw, p in zip(outage_list, prob_desc_list, strict=True):
        key = min(max(round(out_mw, _OUTAGE_KEY_DECIMALS), 0.0), total_capacity_mw)
        if key == 0.0:
            key = 0.0
        merged_out.setdefault(key, []).append(p)

    sorted_out = sorted(merged_out)
    outage_t = tuple(sorted_out)
    prob_desc_t = tuple(math.fsum(merged_out[k]) for k in sorted_out)
    norm = math.fsum(prob_desc_t)
    prob_desc_t = tuple(p / norm for p in prob_desc_t)
    avail_desc_t = tuple(max(0.0, total_capacity_mw - x) for x in outage_t)

    m = len(outage_t)
    cum_tail: list[float] = [0.0] * (m + 1)
    for k in range(m):
        cum_tail[k] = math.fsum(prob_desc_t[k:])
    cum_tail[0] = 1.0
    cum_tail[m] = 0.0

    # Ascending available capacity representation (strictly increasing).
    avail_asc_t = tuple(reversed(avail_desc_t))
    prob_asc_t = tuple(reversed(prob_desc_t))
    cum_prob_prefix: list[float] = [0.0] * (m + 1)
    cum_cap_exp_prefix: list[float] = [0.0] * (m + 1)
    for k in range(1, m + 1):
        cum_prob_prefix[k] = math.fsum(prob_asc_t[:k])
        cum_cap_exp_prefix[k] = math.fsum(
            prob_asc_t[r] * avail_asc_t[r] for r in range(k)
        )
    cum_prob_prefix[m] = 1.0

    expected_outage_mw = math.fsum(outage_t[k] * prob_desc_t[k] for k in range(m))
    expected_available_mw = max(0.0, total_capacity_mw - expected_outage_mw)

    return _CompiledCopt(
        total_capacity_mw=total_capacity_mw,
        expected_outage_mw=expected_outage_mw,
        expected_available_mw=expected_available_mw,
        capacity_step_mw=capacity_step_mw,
        outage_mw=outage_t,
        available_mw_desc=avail_desc_t,
        prob_desc=prob_desc_t,
        cum_prob_tail=tuple(cum_tail),
        available_mw_asc=avail_asc_t,
        prob_asc=prob_asc_t,
        cum_prob_prefix=tuple(cum_prob_prefix),
        cum_cap_exp_prefix=tuple(cum_cap_exp_prefix),
    )


def _build_compiled_copt(
    units_raw: object,
    *,
    capacity_step_mw: float | None = None,
    min_probability: float = 0.0,
) -> _CompiledCopt:
    if isinstance(units_raw, (str, bytes, bytearray, Mapping)) or not isinstance(
        units_raw, Sequence
    ):
        raise TypeError("'units' must be a sequence of generator unit dicts")
    if len(units_raw) == 0:
        raise ValueError("'units' must be non-empty")

    if capacity_step_mw is not None:
        capacity_step_mw = _require_float(
            capacity_step_mw, "capacity_step_mw", min_value=0.0, strict_min=True
        )
    min_probability = _require_float(
        min_probability,
        "min_probability",
        min_value=0.0,
        max_value=1.0,
        strict_max=True,
    )

    parsed_units: list[tuple[float, int, tuple[tuple[float, float], ...]]] = [
        _parse_unit_states(u, idx) for idx, u in enumerate(units_raw)
    ]
    total_capacity_mw = math.fsum(cap * cnt for cap, cnt, _ in parsed_units)

    if capacity_step_mw is None:
        dist: dict[float, float] = {0.0: 1.0}
        for _, cnt, unit_states in parsed_units:
            for _ in range(cnt):
                dist = _convolve_exact_sparse(dist, unit_states)
        return _compile_copt_from_dist(
            dist,
            total_capacity_mw=total_capacity_mw,
            capacity_step_mw=None,
            min_probability=min_probability,
        )

    probs: list[float] = [1.0]
    for _, cnt, unit_states in parsed_units:
        q_states = _quantize_unit_states(unit_states, capacity_step_mw)
        for _ in range(cnt):
            probs = _convolve_quantized_dense(probs, q_states)

    q_dist: dict[float, float] = {
        round(bin_idx * capacity_step_mw, _OUTAGE_KEY_DECIMALS): p
        for bin_idx, p in enumerate(probs)
        if p > 0.0
    }
    return _compile_copt_from_dist(
        q_dist,
        total_capacity_mw=total_capacity_mw,
        capacity_step_mw=capacity_step_mw,
        min_probability=min_probability,
    )


def _copt_to_public_dict(copt: _CompiledCopt) -> dict[str, Any]:
    states: list[dict[str, float]] = [
        {
            "outage_mw": copt.outage_mw[k],
            "available_mw": copt.available_mw_desc[k],
            "probability": copt.prob_desc[k],
            "cumulative_probability": copt.cum_prob_tail[k],
        }
        for k in range(len(copt.outage_mw))
    ]
    return {
        "total_capacity_mw": copt.total_capacity_mw,
        "expected_outage_mw": copt.expected_outage_mw,
        "expected_available_mw": copt.expected_available_mw,
        "fleet_equivalent_for": (
            copt.expected_outage_mw / copt.total_capacity_mw
            if copt.total_capacity_mw > 0.0
            else 0.0
        ),
        "capacity_step_mw": copt.capacity_step_mw,
        "state_count": len(states),
        "probability_sum": math.fsum(copt.prob_desc),
        "states": states,
    }


def _compile_from_public_copt(copt_dict_raw: object) -> _CompiledCopt:
    copt_dict = _require_mapping(copt_dict_raw, "copt")
    total_cap = _require_float(
        copt_dict.get("total_capacity_mw"),
        "copt.total_capacity_mw",
        min_value=0.0,
        strict_min=True,
    )
    step_raw = copt_dict.get("capacity_step_mw")
    step_mw = (
        None
        if step_raw is None
        else _require_float(
            step_raw, "copt.capacity_step_mw", min_value=0.0, strict_min=True
        )
    )
    states_raw = copt_dict.get("states")
    if isinstance(states_raw, (str, bytes, bytearray, Mapping)) or not isinstance(
        states_raw, Sequence
    ):
        raise TypeError("'copt.states' must be a non-empty sequence of state dicts")
    if len(states_raw) == 0:
        raise ValueError("'copt.states' must be non-empty")

    dist_terms: dict[float, list[float]] = {}
    all_probs: list[float] = []
    for idx, s_raw in enumerate(states_raw):
        st = _require_mapping(s_raw, f"copt.states[{idx}]")
        out_mw = _require_float(
            st.get("outage_mw"),
            f"copt.states[{idx}].outage_mw",
            min_value=0.0,
            max_value=total_cap + 1e-11 * max(1.0, total_cap),
        )
        out_mw = min(out_mw, total_cap)
        prob = _require_float(
            st.get("probability"),
            f"copt.states[{idx}].probability",
            min_value=0.0,
            max_value=1.0,
        )
        all_probs.append(prob)
        key = round(out_mw, _OUTAGE_KEY_DECIMALS)
        if key == 0.0:
            key = 0.0
        dist_terms.setdefault(key, []).append(prob)

    prob_total = math.fsum(all_probs)
    if abs(prob_total - 1.0) > _PROBABILITY_SUM_TOL:
        raise ValueError(
            f"'copt.states' probabilities must sum to 1.0, got {prob_total}"
        )
    dist = {k: math.fsum(ps) for k, ps in dist_terms.items()}
    return _compile_copt_from_dist(
        dist,
        total_capacity_mw=total_cap,
        capacity_step_mw=step_mw,
        min_probability=0.0,
    )


def _compile_deterministic_copt(available_capacity_mw: float) -> _CompiledCopt:
    cap = _require_float(available_capacity_mw, "available_capacity_mw", min_value=0.0)
    return _compile_copt_from_dist(
        {0.0: 1.0},
        total_capacity_mw=cap,
        capacity_step_mw=None,
        min_probability=0.0,
    )


def _resolve_copt(
    params: Mapping[str, Any], *, allow_scalar: bool = False
) -> _CompiledCopt:
    has_copt = "copt" in params and params["copt"] is not None
    has_units = "units" in params and params["units"] is not None
    has_scalar = (
        allow_scalar
        and "available_capacity_mw" in params
        and params["available_capacity_mw"] is not None
    )

    provided = int(has_copt) + int(has_units) + int(has_scalar)
    if provided == 0:
        if allow_scalar:
            raise ValueError(
                "Must provide one of 'copt', 'units', or 'available_capacity_mw'"
            )
        raise ValueError("Must provide either 'copt' or 'units'")
    if provided > 1:
        raise ValueError(
            "Provide only one of 'copt', 'units'"
            + (", or 'available_capacity_mw'" if allow_scalar else "")
        )

    if has_copt:
        return _compile_from_public_copt(params["copt"])
    if has_units:
        step_raw = params.get("capacity_step_mw")
        min_p_raw = params.get("min_probability", 0.0)
        return _build_compiled_copt(
            params["units"],
            capacity_step_mw=step_raw,
            min_probability=min_p_raw,
        )
    return _compile_deterministic_copt(params["available_capacity_mw"])


def _convolve_additional_units(
    base_copt: _CompiledCopt,
    additional_units_raw: object,
) -> _CompiledCopt:
    if isinstance(
        additional_units_raw, (str, bytes, bytearray, Mapping)
    ) or not isinstance(additional_units_raw, Sequence):
        raise TypeError("'additional_units' must be a sequence of generator unit dicts")
    if len(additional_units_raw) == 0:
        raise ValueError("'additional_units' must be non-empty when provided")

    parsed = [_parse_unit_states(u, idx) for idx, u in enumerate(additional_units_raw)]
    added_cap = math.fsum(cap * cnt for cap, cnt, _ in parsed)
    new_total_cap = base_copt.total_capacity_mw + added_cap

    if base_copt.capacity_step_mw is None:
        dist: dict[float, float] = {
            base_copt.outage_mw[k]: base_copt.prob_desc[k]
            for k in range(len(base_copt.outage_mw))
        }
        for _, cnt, u_states in parsed:
            for _ in range(cnt):
                dist = _convolve_exact_sparse(dist, u_states)
        return _compile_copt_from_dist(
            dist,
            total_capacity_mw=new_total_cap,
            capacity_step_mw=None,
            min_probability=0.0,
        )

    step = base_copt.capacity_step_mw
    base_states = tuple(
        (base_copt.outage_mw[k], base_copt.prob_desc[k])
        for k in range(len(base_copt.outage_mw))
    )
    q_base = _quantize_unit_states(base_states, step)
    max_b = max(dk for dk, _ in q_base)
    probs: list[float] = [0.0] * (max_b + 1)
    for dk, p in q_base:
        probs[dk] = p
    for _, cnt, u_states in parsed:
        q_u = _quantize_unit_states(u_states, step)
        for _ in range(cnt):
            probs = _convolve_quantized_dense(probs, q_u)
    q_dist: dict[float, float] = {
        round(bin_idx * step, _OUTAGE_KEY_DECIMALS): p
        for bin_idx, p in enumerate(probs)
        if p > 0.0
    }
    return _compile_copt_from_dist(
        q_dist,
        total_capacity_mw=new_total_cap,
        capacity_step_mw=step,
        min_probability=0.0,
    )


def _eval_lolp_and_eup(copt: _CompiledCopt, net_load_mw: float) -> tuple[float, float]:
    """Return exact (LOLP, Expected Unserved Power in MW) at a given net load."""
    eps = 1e-12 * max(1.0, copt.total_capacity_mw)
    idx = _bisect_left(copt.available_mw_asc, net_load_mw - eps)
    if idx == 0:
        return 0.0, 0.0
    lolp = copt.cum_prob_prefix[idx]
    eup = net_load_mw * lolp - copt.cum_cap_exp_prefix[idx]
    if eup < 0.0:
        eup = 0.0
    return lolp, eup


def _evaluate_profile_adequacy(
    copt: _CompiledCopt,
    net_load_mw: Sequence[float],
    step_hours: float,
) -> tuple[list[float], list[float], list[float], float, float]:
    step_lolp: list[float] = []
    step_eup_mw: list[float] = []
    step_eens_mwh: list[float] = []
    for load_val in net_load_mw:
        lolp, eup = _eval_lolp_and_eup(copt, load_val)
        step_lolp.append(lolp)
        step_eup_mw.append(eup)
        step_eens_mwh.append(step_hours * eup)
    lole_hours = math.fsum(step_hours * p for p in step_lolp)
    eens_mwh = math.fsum(step_eens_mwh)
    return step_lolp, step_eup_mw, step_eens_mwh, lole_hours, eens_mwh


# ---------------------------------------------------------------------------
# BESS parsing & Two-Heap Slope Trick exact EENS-minimizing adequacy dispatch
# ---------------------------------------------------------------------------
def _parse_bess(bess_raw: object, step_hours: float) -> _ParsedBess:
    bess = _require_mapping(bess_raw, "bess")

    has_power = "power_mw" in bess and bess["power_mw"] is not None
    has_ch = "charge_power_mw" in bess and bess["charge_power_mw"] is not None
    has_dis = "discharge_power_mw" in bess and bess["discharge_power_mw"] is not None

    if not has_power and not (has_ch and has_dis):
        raise ValueError(
            "bess must specify 'power_mw' or both 'charge_power_mw' and 'discharge_power_mw'"
        )

    if has_power:
        power_mw = _require_float(bess["power_mw"], "bess.power_mw", min_value=0.0)
        charge_power_mw = (
            _require_float(
                bess["charge_power_mw"], "bess.charge_power_mw", min_value=0.0
            )
            if has_ch
            else power_mw
        )
        discharge_power_mw = (
            _require_float(
                bess["discharge_power_mw"], "bess.discharge_power_mw", min_value=0.0
            )
            if has_dis
            else power_mw
        )
    else:
        charge_power_mw = _require_float(
            bess["charge_power_mw"], "bess.charge_power_mw", min_value=0.0
        )
        discharge_power_mw = _require_float(
            bess["discharge_power_mw"], "bess.discharge_power_mw", min_value=0.0
        )
        power_mw = max(charge_power_mw, discharge_power_mw)

    has_energy = "energy_mwh" in bess and bess["energy_mwh"] is not None
    has_duration = "duration_hours" in bess and bess["duration_hours"] is not None
    if has_energy and has_duration:
        energy_mwh = _require_float(
            bess["energy_mwh"], "bess.energy_mwh", min_value=0.0
        )
        duration_hours = _require_float(
            bess["duration_hours"], "bess.duration_hours", min_value=0.0
        )
        if abs(energy_mwh - power_mw * duration_hours) > 1e-6 * max(1.0, energy_mwh):
            raise ValueError(
                "bess 'energy_mwh' and 'power_mw * duration_hours' are inconsistent"
            )
    elif has_energy:
        energy_mwh = _require_float(
            bess["energy_mwh"], "bess.energy_mwh", min_value=0.0
        )
        duration_hours = energy_mwh / power_mw if power_mw > 0.0 else 0.0
    elif has_duration:
        duration_hours = _require_float(
            bess["duration_hours"], "bess.duration_hours", min_value=0.0
        )
        energy_mwh = power_mw * duration_hours
    else:
        raise ValueError("bess must specify either 'energy_mwh' or 'duration_hours'")

    eta_c = _require_float(
        bess.get("charge_efficiency", 1.0),
        "bess.charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_d = _require_float(
        bess.get("discharge_efficiency", 1.0),
        "bess.discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    has_ret = "retention_per_step" in bess and bess["retention_per_step"] is not None
    has_sd = (
        "self_discharge_rate_per_hour" in bess
        and bess["self_discharge_rate_per_hour"] is not None
    )
    if has_ret and has_sd:
        raise ValueError(
            "bess must specify either 'retention_per_step' or "
            "'self_discharge_rate_per_hour', not both"
        )
    if has_ret:
        gamma = _require_float(
            bess["retention_per_step"],
            "bess.retention_per_step",
            min_value=0.0,
            max_value=1.0,
        )
    elif has_sd:
        sd_rate = _require_float(
            bess["self_discharge_rate_per_hour"],
            "bess.self_discharge_rate_per_hour",
            min_value=0.0,
        )
        gamma = max(0.0, 1.0 - sd_rate * step_hours)
    else:
        gamma = 1.0

    min_soc_mwh = _require_float(
        bess.get("min_soc_mwh", 0.0),
        "bess.min_soc_mwh",
        min_value=0.0,
        max_value=energy_mwh,
    )

    has_init_soc = "initial_soc_mwh" in bess and bess["initial_soc_mwh"] is not None
    has_init_frac = (
        "initial_soc_fraction" in bess and bess["initial_soc_fraction"] is not None
    )
    if has_init_soc and has_init_frac:
        raise ValueError(
            "bess must specify either 'initial_soc_mwh' or 'initial_soc_fraction', not both"
        )
    if has_init_soc:
        initial_soc_mwh = _require_float(
            bess["initial_soc_mwh"],
            "bess.initial_soc_mwh",
            min_value=min_soc_mwh,
            max_value=energy_mwh,
        )
    elif has_init_frac:
        frac = _require_float(
            bess["initial_soc_fraction"],
            "bess.initial_soc_fraction",
            min_value=0.0,
            max_value=1.0,
        )
        initial_soc_mwh = min_soc_mwh + frac * (energy_mwh - min_soc_mwh)
    else:
        initial_soc_mwh = min_soc_mwh + 0.5 * (energy_mwh - min_soc_mwh)

    if "final_min_soc_mwh" in bess and bess["final_min_soc_mwh"] is not None:
        final_min_soc_mwh = _require_float(
            bess["final_min_soc_mwh"],
            "bess.final_min_soc_mwh",
            min_value=min_soc_mwh,
            max_value=energy_mwh,
        )
    else:
        final_min_soc_mwh = min_soc_mwh

    th_raw = bess.get("peak_shaving_threshold_mw")
    peak_shaving_threshold_mw = (
        None
        if th_raw is None
        else _require_float(th_raw, "bess.peak_shaving_threshold_mw")
    )

    return _ParsedBess(
        power_mw=power_mw,
        charge_power_mw=charge_power_mw,
        discharge_power_mw=discharge_power_mw,
        energy_mwh=energy_mwh,
        duration_hours=duration_hours,
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
        retention_per_step=gamma,
        min_soc_mwh=min_soc_mwh,
        initial_soc_mwh=initial_soc_mwh,
        final_min_soc_mwh=final_min_soc_mwh,
        peak_shaving_threshold_mw=peak_shaving_threshold_mw,
    )


def _build_step_cost_segments(
    copt: _CompiledCopt,
    load_mw: float,
    bess: _ParsedBess,
    step_hours: float,
) -> tuple[float, float, list[tuple[float, float]]]:
    """Build exact convex piecewise-linear segments (slope, width) of step EENS cost g_t(u).

    u = (eta_c * c - d / eta_d) * dt in [u_min, u_max].
    Segments are guaranteed sorted in non-decreasing slope order.
    """
    eta_c = bess.charge_efficiency
    eta_d = bess.discharge_efficiency
    u_min = -(bess.discharge_power_mw * step_hours) / eta_d
    u_max = eta_c * bess.charge_power_mw * step_hours
    segments: list[tuple[float, float]] = []

    avail_asc = copt.available_mw_asc
    cum_prob = copt.cum_prob_prefix

    # Discharge half: u in [u_min, 0], L(u) = load_mw + (eta_d / dt) * u in [l_lo, load_mw]
    if bess.discharge_power_mw > 0.0:
        l_lo = load_mw - bess.discharge_power_mw
        l_hi = load_mw
        i_start = _bisect_right(avail_asc, l_lo)
        i_end = _bisect_left(avail_asc, l_hi)
        u_scale_dis = step_hours / eta_d
        prev_l = l_lo
        cur_idx = i_start
        for k in range(i_start, i_end):
            bp = avail_asc[k]
            w_l = bp - prev_l
            if w_l > 0.0:
                segments.append((eta_d * cum_prob[cur_idx], w_l * u_scale_dis))
            prev_l = bp
            cur_idx = k + 1
        w_last = l_hi - prev_l
        if w_last > 0.0:
            segments.append((eta_d * cum_prob[cur_idx], w_last * u_scale_dis))

    # Charge half: u in [0, u_max], L(u) = load_mw + u / (eta_c * dt) in [load_mw, l_hi]
    if bess.charge_power_mw > 0.0:
        l_lo = load_mw
        l_hi = load_mw + bess.charge_power_mw
        i_start = _bisect_right(avail_asc, l_lo)
        i_end = _bisect_left(avail_asc, l_hi)
        u_scale_ch = eta_c * step_hours
        inv_eta_c = 1.0 / eta_c
        prev_l = l_lo
        cur_idx = i_start
        for k in range(i_start, i_end):
            bp = avail_asc[k]
            w_l = bp - prev_l
            if w_l > 0.0:
                segments.append((inv_eta_c * cum_prob[cur_idx], w_l * u_scale_ch))
            prev_l = bp
            cur_idx = k + 1
        w_last = l_hi - prev_l
        if w_last > 0.0:
            segments.append((inv_eta_c * cum_prob[cur_idx], w_last * u_scale_ch))

    return u_min, u_max, segments


def _u_interval_for_dual_slope(
    u_min: float,
    u_max: float,
    segments: Sequence[tuple[float, float]],
    lam: float,
) -> tuple[float, float]:
    """Return [u_lo, u_hi] = {u in [u_min, u_max] : lam in subdifferential of g_t(u)}."""
    eps = 1e-11 * max(1.0, abs(lam))
    w_below: list[float] = []
    w_at_or_below: list[float] = []
    for slope, width in segments:
        if slope < lam - eps:
            w_below.append(width)
            w_at_or_below.append(width)
        elif slope <= lam + eps:
            w_at_or_below.append(width)
        else:
            break
    u_lo = min(max(u_min + math.fsum(w_below), u_min), u_max)
    u_hi = min(max(u_min + math.fsum(w_at_or_below), u_lo), u_max)
    return u_lo, u_hi


class _TwoHeapSlopeTrick:
    """Exact two-heap (min-heap + max-heap) Slope Trick DP envelope for convex storage."""

    def __init__(self, initial_soc_mwh: float) -> None:
        self.dom_lo: float = initial_soc_mwh
        self.dom_hi: float = initial_soc_mwh
        self.width_scale: float = 1.0
        self.slope_scale: float = 1.0
        self._min_heap: list[tuple[float, int]] = []
        self._max_heap: list[tuple[float, int]] = []
        self._seg_width: dict[int, float] = {}
        self._seg_slope: dict[int, float] = {}
        self._next_id: int = 0
        self.renormalization_count: int = 0

    def _renormalize(self) -> None:
        w_s = self.width_scale
        m_s = self.slope_scale
        new_min: list[tuple[float, int]] = []
        new_max: list[tuple[float, int]] = []
        for sid, stored_w in list(self._seg_width.items()):
            actual_w = stored_w * w_s
            stored_m = self._seg_slope[sid]
            actual_m = 0.0 if stored_m == 0.0 else stored_m * m_s
            if actual_w <= 0.0 or not math.isfinite(actual_m):
                del self._seg_width[sid]
                del self._seg_slope[sid]
                continue
            self._seg_width[sid] = actual_w
            self._seg_slope[sid] = actual_m
            new_min.append((actual_m, sid))
            new_max.append((-actual_m, sid))
        heapq.heapify(new_min)
        heapq.heapify(new_max)
        self._min_heap = new_min
        self._max_heap = new_max
        self.width_scale = 1.0
        self.slope_scale = 1.0
        self.renormalization_count += 1

    def _reset_decoupled(self) -> None:
        self._min_heap.clear()
        self._max_heap.clear()
        self._seg_width.clear()
        self._seg_slope.clear()
        self.dom_lo = 0.0
        self.dom_hi = 0.0
        self.width_scale = 1.0
        self.slope_scale = 1.0

    def scale_retention(self, gamma: float) -> None:
        if gamma < _MIN_COUPLED_RETENTION:
            self._reset_decoupled()
            return
        if gamma == 1.0:
            return
        next_slope_scale = self.slope_scale / gamma
        if not math.isfinite(next_slope_scale):
            self._reset_decoupled()
            return
        self.dom_lo *= gamma
        self.dom_hi *= gamma
        self.width_scale *= gamma
        self.slope_scale = next_slope_scale
        if self.width_scale < _RENORM_SCALE_MIN or self.slope_scale > _RENORM_SCALE_MAX:
            self._renormalize()

    def convolve_segments(
        self,
        u_min: float,
        u_max: float,
        segments: Sequence[tuple[float, float]],
    ) -> None:
        self.dom_lo += u_min
        self.dom_hi += u_max
        inv_w = 1.0 / self.width_scale
        inv_s = 1.0 / self.slope_scale
        for slope, width in segments:
            if width <= 0.0:
                continue
            sid = self._next_id
            self._next_id += 1
            s_stored = 0.0 if slope == 0.0 else slope * inv_s
            w_stored = width * inv_w
            self._seg_width[sid] = w_stored
            self._seg_slope[sid] = s_stored
            heapq.heappush(self._min_heap, (s_stored, sid))
            heapq.heappush(self._max_heap, (-s_stored, sid))

    def clamp_domain(self, lo_bound: float, hi_bound: float) -> tuple[float, float]:
        scale_ref = max(1.0, abs(lo_bound), abs(hi_bound))
        feas_tol = 1e-10 * scale_ref
        if self.dom_hi < lo_bound - feas_tol or self.dom_lo > hi_bound + feas_tol:
            raise ValueError(
                "BESS adequacy dispatch constraints are infeasible "
                f"(reachable SoC [{self.dom_lo:.6g}, {self.dom_hi:.6g}] vs "
                f"required [{lo_bound:.6g}, {hi_bound:.6g}])"
            )

        dust_tol = 1e-13 * scale_ref
        left_cut = -math.inf
        right_cut = math.inf

        if self.dom_lo < lo_bound:
            need = lo_bound - self.dom_lo
            if need > dust_tol:
                need_stored = need / self.width_scale
                while need_stored > 0.0 and self._min_heap:
                    s_stored, sid = self._min_heap[0]
                    w_stored = self._seg_width.get(sid)
                    if w_stored is None:
                        heapq.heappop(self._min_heap)
                        continue
                    left_cut = 0.0 if s_stored == 0.0 else s_stored * self.slope_scale
                    if w_stored <= need_stored + 1e-14 * max(1.0, w_stored):
                        need_stored = max(0.0, need_stored - w_stored)
                        del self._seg_width[sid]
                        del self._seg_slope[sid]
                        heapq.heappop(self._min_heap)
                    else:
                        self._seg_width[sid] = w_stored - need_stored
                        need_stored = 0.0
            self.dom_lo = lo_bound

        if self.dom_hi > hi_bound:
            need = self.dom_hi - hi_bound
            if need > dust_tol:
                need_stored = need / self.width_scale
                while need_stored > 0.0 and self._max_heap:
                    neg_s_stored, sid = self._max_heap[0]
                    w_stored = self._seg_width.get(sid)
                    if w_stored is None:
                        heapq.heappop(self._max_heap)
                        continue
                    right_cut = (
                        0.0
                        if neg_s_stored == 0.0
                        else (-neg_s_stored) * self.slope_scale
                    )
                    if w_stored <= need_stored + 1e-14 * max(1.0, w_stored):
                        need_stored = max(0.0, need_stored - w_stored)
                        del self._seg_width[sid]
                        del self._seg_slope[sid]
                        heapq.heappop(self._max_heap)
                    else:
                        self._seg_width[sid] = w_stored - need_stored
                        need_stored = 0.0
            self.dom_hi = hi_bound

        if self.dom_hi <= self.dom_lo + dust_tol:
            self.dom_hi = self.dom_lo
            self._min_heap.clear()
            self._max_heap.clear()
            self._seg_width.clear()
            self._seg_slope.clear()
        elif (
            len(self._min_heap) > 4 * len(self._seg_width) + _HEAP_COMPACT_SLACK
            or len(self._max_heap) > 4 * len(self._seg_width) + _HEAP_COMPACT_SLACK
        ):
            self._renormalize()

        return left_cut, right_cut


def _dispatch_bess_slope_trick(
    copt: _CompiledCopt,
    net_load_mw: Sequence[float],
    bess: _ParsedBess,
    step_hours: float,
) -> tuple[list[float], list[float], list[float], list[float], int]:
    """Exact O(T log T) two-heap Slope Trick EENS-minimizing BESS dispatch."""
    horizon = len(net_load_mw)
    gamma = bess.retention_per_step
    gamma_dp = 0.0 if gamma < _MIN_COUPLED_RETENTION else gamma
    eta_c = bess.charge_efficiency
    eta_d = bess.discharge_efficiency

    envelope = _TwoHeapSlopeTrick(bess.initial_soc_mwh)

    step_u_min: list[float] = []
    step_u_max: list[float] = []
    step_segments: list[list[tuple[float, float]]] = []
    left_cuts: list[float] = []
    right_cuts: list[float] = []

    # 1. Forward DP pass (O(T log T) amortized)
    for t in range(horizon):
        envelope.scale_retention(gamma_dp)
        u_min, u_max, segs = _build_step_cost_segments(
            copt, net_load_mw[t], bess, step_hours
        )
        step_u_min.append(u_min)
        step_u_max.append(u_max)
        step_segments.append(segs)
        envelope.convolve_segments(u_min, u_max, segs)

        lo_bound = bess.final_min_soc_mwh if t == horizon - 1 else bess.min_soc_mwh
        hi_bound = bess.energy_mwh
        l_cut, r_cut = envelope.clamp_domain(lo_bound, hi_bound)
        left_cuts.append(l_cut)
        right_cuts.append(r_cut)

    # 2. Backward exact dual (co-state) pass (O(T))
    lam_star: list[float] = [0.0] * horizon
    lam_tilde: list[float] = [0.0] * horizon
    next_lam_star = 0.0
    for t in range(horizon - 1, -1, -1):
        lam_star[t] = next_lam_star
        l_cut = left_cuts[t]
        r_cut = right_cuts[t]
        clipped = next_lam_star
        if clipped < l_cut:
            clipped = l_cut
        if clipped > r_cut:
            clipped = r_cut
        lam_tilde[t] = clipped
        next_lam_star = gamma_dp * clipped

    # 3. Forward primal reachability under KKT complementary slackness (O(T))
    reach_lo: list[float] = [0.0] * horizon
    reach_hi: list[float] = [0.0] * horizon
    u_lo_list: list[float] = [0.0] * horizon
    u_hi_list: list[float] = [0.0] * horizon

    prev_lo = bess.initial_soc_mwh
    prev_hi = bess.initial_soc_mwh
    for t in range(horizon):
        u_lo, u_hi = _u_interval_for_dual_slope(
            step_u_min[t], step_u_max[t], step_segments[t], lam_tilde[t]
        )
        u_lo_list[t] = u_lo
        u_hi_list[t] = u_hi

        e_lo = bess.final_min_soc_mwh if t == horizon - 1 else bess.min_soc_mwh
        e_hi = bess.energy_mwh
        eps_s = 1e-11 * max(1.0, abs(lam_star[t]), abs(lam_tilde[t]))
        if lam_star[t] < left_cuts[t] - eps_s:
            box_lo, box_hi = e_lo, e_lo
        elif lam_star[t] > right_cuts[t] + eps_s:
            box_lo, box_hi = e_hi, e_hi
        else:
            box_lo, box_hi = e_lo, e_hi

        r_lo = max(box_lo, gamma_dp * prev_lo + u_lo)
        r_hi = min(box_hi, gamma_dp * prev_hi + u_hi)
        if r_lo > r_hi:
            mid = 0.5 * (r_lo + r_hi)
            mid = min(max(mid, e_lo), e_hi)
            r_lo = mid
            r_hi = mid
        reach_lo[t] = r_lo
        reach_hi[t] = r_hi
        prev_lo = r_lo
        prev_hi = r_hi

    # 4. Backward primal trajectory extraction (O(T))
    soc: list[float] = [0.0] * horizon
    soc[horizon - 1] = reach_lo[horizon - 1]
    for t in range(horizon - 1, 0, -1):
        if gamma_dp == 0.0:
            soc[t - 1] = reach_lo[t - 1]
        else:
            lo_prev = max(reach_lo[t - 1], (soc[t] - u_hi_list[t]) / gamma_dp)
            hi_prev = min(reach_hi[t - 1], (soc[t] - u_lo_list[t]) / gamma_dp)
            if lo_prev <= hi_prev:
                soc[t - 1] = lo_prev
            else:
                mid = 0.5 * (lo_prev + hi_prev)
                soc[t - 1] = min(max(mid, reach_lo[t - 1]), reach_hi[t - 1])

    # 5. Convert exact SoC transitions into physical charge/discharge schedules
    charge_mw: list[float] = [0.0] * horizon
    discharge_mw: list[float] = [0.0] * horizon
    net_after: list[float] = [0.0] * horizon
    prev_soc = bess.initial_soc_mwh
    for t in range(horizon):
        u_t = soc[t] - gamma * prev_soc
        if u_t >= 0.0:
            c_t = (
                min(bess.charge_power_mw, u_t / (eta_c * step_hours))
                if bess.charge_power_mw > 0.0
                else 0.0
            )
            d_t = 0.0
        else:
            c_t = 0.0
            d_t = (
                min(bess.discharge_power_mw, (-u_t) * eta_d / step_hours)
                if bess.discharge_power_mw > 0.0
                else 0.0
            )
        charge_mw[t] = c_t
        discharge_mw[t] = d_t
        net_after[t] = net_load_mw[t] + c_t - d_t
        # Keep exact physical SoC consistency with dispatched powers
        soc[t] = min(
            max(
                gamma * prev_soc + (eta_c * c_t - d_t / eta_d) * step_hours,
                bess.min_soc_mwh,
            ),
            bess.energy_mwh,
        )
        prev_soc = soc[t]

    return charge_mw, discharge_mw, soc, net_after, envelope.renormalization_count


def _default_greedy_threshold(copt: _CompiledCopt) -> float:
    """Default peak-shaving threshold (MW) derived strictly from fleet COPT."""
    # Highest available capacity whose strict outage probability P(A < A_k) <= 1%.
    threshold = copt.available_mw_asc[0]
    for k in range(len(copt.available_mw_asc)):
        if copt.cum_prob_prefix[k] <= 0.01:
            threshold = copt.available_mw_asc[k]
        else:
            break
    return threshold


def _dispatch_bess_greedy(
    copt: _CompiledCopt,
    net_load_mw: Sequence[float],
    bess: _ParsedBess,
    step_hours: float,
) -> tuple[list[float], list[float], list[float], list[float], int]:
    """Greedy sequential peak-shaving BESS adequacy dispatch."""
    horizon = len(net_load_mw)
    gamma = bess.retention_per_step
    eta_c = bess.charge_efficiency
    eta_d = bess.discharge_efficiency
    threshold = (
        bess.peak_shaving_threshold_mw
        if bess.peak_shaving_threshold_mw is not None
        else _default_greedy_threshold(copt)
    )

    charge_mw: list[float] = [0.0] * horizon
    discharge_mw: list[float] = [0.0] * horizon
    soc: list[float] = [0.0] * horizon
    net_after: list[float] = [0.0] * horizon

    prev_soc = bess.initial_soc_mwh
    for t in range(horizon):
        avail_soc = gamma * prev_soc
        e_lo = bess.final_min_soc_mwh if t == horizon - 1 else bess.min_soc_mwh
        load_t = net_load_mw[t]

        c_t = 0.0
        d_t = 0.0
        if avail_soc < e_lo:
            # Mandatory recharge to respect minimum SoC after self-discharge.
            req_c = (e_lo - avail_soc) / (eta_c * step_hours)
            if req_c > bess.charge_power_mw + 1e-10 * max(1.0, bess.charge_power_mw):
                raise ValueError(
                    "BESS greedy dispatch infeasible: charge power cannot satisfy min_soc_mwh"
                )
            c_t = min(bess.charge_power_mw, req_c)
        elif load_t > threshold and bess.discharge_power_mw > 0.0:
            max_dis_energy = max(0.0, (avail_soc - e_lo) * eta_d / step_hours)
            d_t = min(load_t - threshold, bess.discharge_power_mw, max_dis_energy)
        elif load_t < threshold and bess.charge_power_mw > 0.0:
            max_ch_energy = max(
                0.0, (bess.energy_mwh - avail_soc) / (eta_c * step_hours)
            )
            c_t = min(threshold - load_t, bess.charge_power_mw, max_ch_energy)

        next_soc = avail_soc + (eta_c * c_t - d_t / eta_d) * step_hours
        next_soc = min(max(next_soc, bess.min_soc_mwh), bess.energy_mwh)
        charge_mw[t] = c_t
        discharge_mw[t] = d_t
        soc[t] = next_soc
        net_after[t] = load_t + c_t - d_t
        prev_soc = next_soc

    return charge_mw, discharge_mw, soc, net_after, 0


def _dispatch_bess_internal(
    copt: _CompiledCopt,
    net_load_mw: Sequence[float],
    bess: _ParsedBess,
    step_hours: float,
    dispatch_mode: str,
) -> tuple[list[float], list[float], list[float], list[float], int]:
    if dispatch_mode == "optimal":
        return _dispatch_bess_slope_trick(copt, net_load_mw, bess, step_hours)
    if dispatch_mode == "greedy":
        return _dispatch_bess_greedy(copt, net_load_mw, bess, step_hours)
    raise ValueError(
        f"'dispatch_mode' must be 'optimal' or 'greedy', got {dispatch_mode!r}"
    )


# ---------------------------------------------------------------------------
# Reliability standard resolution
# ---------------------------------------------------------------------------
def _resolve_reliability_standard(
    country_code_raw: object,
    custom_standard_raw: object,
) -> tuple[str, float]:
    country = _require_str(country_code_raw, "country_code").upper()
    if custom_standard_raw is not None:
        std_hours = _require_float(
            custom_standard_raw,
            "reliability_standard_lole_hours",
            min_value=0.0,
        )
        return country, std_hours
    if country == "CUSTOM":
        raise ValueError(
            "'reliability_standard_lole_hours' is required when country_code='CUSTOM'"
        )
    if country not in EU_LOLE_STANDARDS_HOURS:
        supported = ", ".join(sorted(EU_LOLE_STANDARDS_HOURS))
        raise ValueError(
            f"Unsupported country_code {country!r}; expected one of {supported}, or 'CUSTOM'"
        )
    return country, EU_LOLE_STANDARDS_HOURS[country]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def build_copt(params: Mapping[str, Any]) -> dict[str, Any]:
    """Build an exact (or MW-step quantized) discrete Capacity Outage Probability Table.

    Args:
        params: Mapping with keys:
            - ``units``: Non-empty sequence of unit dicts. Each unit specifies
              ``capacity_mw`` (> 0), optional ``count`` (>= 1), and either
              ``forced_outage_rate`` in [0, 1] or ``outage_states`` (sequence of
              ``{"outage_mw": float, "probability": float}`` summing to 1.0).
            - ``capacity_step_mw`` (optional float > 0): MW discretization step
              using mean-preserving linear interpolation onto integer bins.
              Omit or set to ``None`` for exact sparse convolution.
            - ``min_probability`` (optional float in [0, 1), default 0.0):
              Optional post-convolution state pruning threshold.

    Returns:
        Dict with ``total_capacity_mw``, ``expected_outage_mw``,
        ``expected_available_mw``, ``fleet_equivalent_for``,
        ``capacity_step_mw``, ``state_count``, ``probability_sum``, and
        ``states`` (sorted by ascending ``outage_mw``).
    """
    cfg = _require_mapping(params, "params")
    if "units" not in cfg:
        raise ValueError("'units' is required")
    compiled = _build_compiled_copt(
        cfg["units"],
        capacity_step_mw=cfg.get("capacity_step_mw"),
        min_probability=cfg.get("min_probability", 0.0),
    )
    return _copt_to_public_dict(compiled)


def dispatch_bess_adequacy(params: Mapping[str, Any]) -> dict[str, Any]:
    """Dispatch a duration-limited BESS for resource adequacy (EENS minimization).

    Args:
        params: Mapping with keys:
            - ``net_load_mw``: Non-empty sequence of net loads before BESS (MW).
            - ``bess``: BESS parameter dict (``power_mw`` or ``charge_power_mw`` &
              ``discharge_power_mw``, ``energy_mwh`` or ``duration_hours``,
              ``charge_efficiency``, ``discharge_efficiency``,
              ``self_discharge_rate_per_hour`` or ``retention_per_step``,
              optional ``min_soc_mwh``, ``initial_soc_mwh``/``initial_soc_fraction``,
              ``final_min_soc_mwh``, ``peak_shaving_threshold_mw``).
            - One of ``copt``, ``units``, or ``available_capacity_mw`` (MW).
            - ``step_hours`` (optional float > 0, default 1.0): MTU duration in hours.
            - ``dispatch_mode`` (optional str, default ``"optimal"``):
              ``"optimal"`` (exact O(T log T) two-heap Slope Trick EENS minimization)
              or ``"greedy"`` (greedy peak-shaving).

    Returns:
        Dict with ``dispatch_mode``, ``charge_mw``, ``discharge_mw``, ``soc_mwh``,
        ``net_load_after_bess_mw``, ``eens_before_mwh``, ``eens_after_mwh``,
        ``eens_reduction_mwh``, ``total_charged_mwh``, ``total_discharged_mwh``,
        ``retention_per_step``, and ``renormalization_count``.
    """
    cfg = _require_mapping(params, "params")
    net_load = _require_float_sequence(cfg.get("net_load_mw"), "net_load_mw")
    step_hours = _require_float(
        cfg.get("step_hours", _DEFAULT_STEP_HOURS),
        "step_hours",
        min_value=0.0,
        strict_min=True,
    )
    dispatch_mode = _require_str(cfg.get("dispatch_mode", "optimal"), "dispatch_mode")
    copt = _resolve_copt(cfg, allow_scalar=True)
    bess = _parse_bess(cfg.get("bess"), step_hours)

    _, _, _, _, eens_before = _evaluate_profile_adequacy(copt, net_load, step_hours)
    charge_mw, discharge_mw, soc_mwh, net_after, renorm_count = _dispatch_bess_internal(
        copt, net_load, bess, step_hours, dispatch_mode
    )
    _, _, _, _, eens_after = _evaluate_profile_adequacy(copt, net_after, step_hours)

    return {
        "dispatch_mode": dispatch_mode,
        "charge_mw": charge_mw,
        "discharge_mw": discharge_mw,
        "soc_mwh": soc_mwh,
        "net_load_after_bess_mw": net_after,
        "eens_before_mwh": eens_before,
        "eens_after_mwh": eens_after,
        "eens_reduction_mwh": max(0.0, eens_before - eens_after),
        "total_charged_mwh": math.fsum(step_hours * p for p in charge_mw),
        "total_discharged_mwh": math.fsum(step_hours * p for p in discharge_mw),
        "retention_per_step": bess.retention_per_step,
        "renormalization_count": renorm_count,
    }


def calculate_resource_adequacy(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute ENTSO-E ERAA resource adequacy metrics (LOLP, LOLE, EENS/EUE, VoLL).

    Args:
        params: Mapping with keys:
            - ``load_mw``: Non-empty sequence of gross demand (MW) per MTU.
            - ``units`` or ``copt``: Dispatchable thermal/firm fleet specification.
            - ``capacity_step_mw`` (optional float > 0): COPT quantization step (MW).
            - ``step_hours`` (optional float > 0, default 1.0): MTU duration (hours).
            - ``pv_profile_mw`` (optional sequence of float >= 0): PV output (MW).
            - ``wind_profile_mw`` (optional sequence of float >= 0): Wind output (MW).
            - ``bess`` (optional dict): Duration-limited BESS specification.
            - ``dispatch_mode`` (optional str, default ``"optimal"``): BESS mode.
            - ``country_code`` (optional str, default ``"NL"``): ``"NL"``, ``"BE"``,
              ``"FR"``, ``"DE"``, ``"SE"``, or ``"CUSTOM"``.
            - ``reliability_standard_lole_hours`` (optional float >= 0): Override
              (or required when ``country_code="CUSTOM"``).
            - ``voll_eur_per_mwh`` (optional float >= 0, default 10000.0): VoLL.
            - ``include_timeseries`` (optional bool, default True): Include per-MTU
              arrays in output.

    Returns:
        Dict with ENTSO-E ERAA reliability KPIs, compliance status, VoLL risk cost,
        COPT summary, and optional per-MTU timeseries and BESS dispatch summary.
    """
    cfg = _require_mapping(params, "params")
    load_mw = _require_float_sequence(cfg.get("load_mw"), "load_mw")
    horizon = len(load_mw)
    step_hours = _require_float(
        cfg.get("step_hours", _DEFAULT_STEP_HOURS),
        "step_hours",
        min_value=0.0,
        strict_min=True,
    )
    voll = _require_float(
        cfg.get("voll_eur_per_mwh", _DEFAULT_VOLL_EUR_PER_MWH),
        "voll_eur_per_mwh",
        min_value=0.0,
    )
    include_ts = _require_bool(
        cfg.get("include_timeseries", True), "include_timeseries"
    )
    country_code, lole_standard = _resolve_reliability_standard(
        cfg.get("country_code", _DEFAULT_COUNTRY_CODE),
        cfg.get("reliability_standard_lole_hours"),
    )
    copt = _resolve_copt(cfg, allow_scalar=False)

    pv_raw = cfg.get("pv_profile_mw")
    wind_raw = cfg.get("wind_profile_mw")
    pv_profile = (
        _require_float_sequence(
            pv_raw, "pv_profile_mw", expected_length=horizon, min_value=0.0
        )
        if pv_raw is not None
        else None
    )
    wind_profile = (
        _require_float_sequence(
            wind_raw, "wind_profile_mw", expected_length=horizon, min_value=0.0
        )
        if wind_raw is not None
        else None
    )

    net_load_pre_bess: list[float] = []
    for t in range(horizon):
        vre = 0.0
        if pv_profile is not None:
            vre += pv_profile[t]
        if wind_profile is not None:
            vre += wind_profile[t]
        net_load_pre_bess.append(load_mw[t] - vre)

    bess_summary: dict[str, Any] | None = None
    if cfg.get("bess") is not None:
        dispatch_mode = _require_str(
            cfg.get("dispatch_mode", "optimal"), "dispatch_mode"
        )
        bess = _parse_bess(cfg["bess"], step_hours)
        _, _, _, _, eens_pre = _evaluate_profile_adequacy(
            copt, net_load_pre_bess, step_hours
        )
        charge_mw, discharge_mw, soc_mwh, effective_net_load, renorm_count = (
            _dispatch_bess_internal(
                copt, net_load_pre_bess, bess, step_hours, dispatch_mode
            )
        )
        _, _, _, _, eens_post = _evaluate_profile_adequacy(
            copt, effective_net_load, step_hours
        )
        bess_summary = {
            "dispatch_mode": dispatch_mode,
            "eens_before_mwh": eens_pre,
            "eens_after_mwh": eens_post,
            "eens_reduction_mwh": max(0.0, eens_pre - eens_post),
            "total_charged_mwh": math.fsum(step_hours * p for p in charge_mw),
            "total_discharged_mwh": math.fsum(step_hours * p for p in discharge_mw),
            "retention_per_step": bess.retention_per_step,
            "renormalization_count": renorm_count,
        }
        if include_ts:
            bess_summary["charge_mw"] = charge_mw
            bess_summary["discharge_mw"] = discharge_mw
            bess_summary["soc_mwh"] = soc_mwh
    else:
        effective_net_load = net_load_pre_bess

    step_lolp, step_eup_mw, step_eens_mwh, lole_hours, eens_mwh = (
        _evaluate_profile_adequacy(copt, effective_net_load, step_hours)
    )

    peak_idx = 0
    peak_net_load = effective_net_load[0]
    for t in range(1, horizon):
        if effective_net_load[t] > peak_net_load:
            peak_net_load = effective_net_load[t]
            peak_idx = t

    horizon_hours = horizon * step_hours
    annual_scale = _HOURS_PER_YEAR / horizon_hours
    annualized_lole = lole_hours * annual_scale
    annualized_eens = eens_mwh * annual_scale

    reserve_margin_pct: float | None = (
        ((copt.total_capacity_mw - peak_net_load) / peak_net_load) * 100.0
        if peak_net_load > 0.0
        else None
    )
    expected_reserve_margin_pct: float | None = (
        ((copt.expected_available_mw - peak_net_load) / peak_net_load) * 100.0
        if peak_net_load > 0.0
        else None
    )

    result: dict[str, Any] = {
        "horizon_steps": horizon,
        "step_hours": step_hours,
        "horizon_hours": horizon_hours,
        "lole_hours": lole_hours,
        "annualized_lole_hours": annualized_lole,
        "eens_mwh": eens_mwh,
        "eue_mwh": eens_mwh,
        "annualized_eens_mwh": annualized_eens,
        "lolp_peak": step_lolp[peak_idx],
        "max_lolp": max(step_lolp),
        "expected_unserved_demand_at_peak_mw": step_eup_mw[peak_idx],
        "peak_gross_load_mw": max(load_mw),
        "peak_net_load_mw": peak_net_load,
        "peak_step_index": peak_idx,
        "total_installed_capacity_mw": copt.total_capacity_mw,
        "expected_available_capacity_mw": copt.expected_available_mw,
        "reserve_margin_pct": reserve_margin_pct,
        "expected_reserve_margin_pct": expected_reserve_margin_pct,
        "voll_eur_per_mwh": voll,
        "voll_risk_cost_eur": voll * eens_mwh,
        "annualized_voll_risk_cost_eur": voll * annualized_eens,
        "country_code": country_code,
        "reliability_standard_lole_hours": lole_standard,
        "lole_margin_hours": lole_standard - lole_hours,
        "is_compliant": lole_hours <= lole_standard * (1.0 + 1e-12),
        "copt_state_count": len(copt.outage_mw),
        "bess_dispatch": bess_summary,
    }
    if include_ts:
        result["step_lolp"] = step_lolp
        result["step_expected_unserved_mw"] = step_eup_mw
        result["step_eens_mwh"] = step_eens_mwh
        result["net_load_mw"] = effective_net_load
    return result


# ---------------------------------------------------------------------------
# Internal ELCC bisection engine
# ---------------------------------------------------------------------------
def _eval_lole_eens_with_shift(
    copt: _CompiledCopt,
    base_net_load: Sequence[float],
    delta_load_mw: float,
    step_hours: float,
    bess: _ParsedBess | None,
    dispatch_mode: str,
) -> tuple[float, float]:
    shifted = [load_val + delta_load_mw for load_val in base_net_load]
    if bess is not None:
        _, _, _, effective_net, _ = _dispatch_bess_internal(
            copt, shifted, bess, step_hours, dispatch_mode
        )
    else:
        effective_net = shifted
    _, _, _, lole_hours, eens_mwh = _evaluate_profile_adequacy(
        copt, effective_net, step_hours
    )
    return lole_hours, eens_mwh


def _calibrate_base_load_to_target_lole(
    copt: _CompiledCopt,
    load_mw: Sequence[float],
    step_hours: float,
    target_lole_hours: float,
    tolerance_mw: float,
    max_iterations: int,
) -> float:
    """Find uniform load shift delta_0 so LOLE(Load + delta_0, Fleet) matches target."""
    horizon_hours = len(load_mw) * step_hours
    if target_lole_hours <= 0.0 or target_lole_hours >= horizon_hours:
        raise ValueError(
            f"'target_lole_hours' must lie strictly inside (0, {horizon_hours}), "
            f"got {target_lole_hours}"
        )

    base_lole, _ = _eval_lole_eens_with_shift(
        copt, load_mw, 0.0, step_hours, None, "optimal"
    )
    if abs(base_lole - target_lole_hours) <= 1e-12 * target_lole_hours:
        return 0.0

    step_size = max(copt.total_capacity_mw * 0.1, 1.0)
    if base_lole < target_lole_hours:
        lo = 0.0
        hi = step_size
        for _ in range(60):
            lole_hi, _ = _eval_lole_eens_with_shift(
                copt, load_mw, hi, step_hours, None, "optimal"
            )
            if lole_hi >= target_lole_hours:
                break
            hi *= 2.0
    else:
        hi = 0.0
        lo = -step_size
        for _ in range(60):
            lole_lo, _ = _eval_lole_eens_with_shift(
                copt, load_mw, lo, step_hours, None, "optimal"
            )
            if lole_lo <= target_lole_hours:
                break
            lo *= 2.0

    for _ in range(max_iterations):
        if hi - lo <= tolerance_mw:
            break
        mid = 0.5 * (lo + hi)
        lole_mid, _ = _eval_lole_eens_with_shift(
            copt, load_mw, mid, step_hours, None, "optimal"
        )
        if lole_mid < target_lole_hours:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _bisect_elcc_root(
    res_copt: _CompiledCopt,
    res_net_load: Sequence[float],
    step_hours: float,
    bess: _ParsedBess | None,
    dispatch_mode: str,
    metric: str,
    target_lole: float,
    target_eens: float,
    nameplate_mw: float,
    tolerance_mw: float,
    max_iterations: int,
) -> tuple[float, int, bool, float, float]:
    """Exact bisection for Delta L matching base LOLE or EENS."""
    lole_0, eens_0 = _eval_lole_eens_with_shift(
        res_copt, res_net_load, 0.0, step_hours, bess, dispatch_mode
    )

    if metric == "eens":
        if eens_0 >= target_eens * (1.0 - 1e-12):
            return 0.0, 0, True, lole_0, eens_0

        lo = 0.0
        hi = max(nameplate_mw, 1.0)
        iters = 0
        for _ in range(60):
            _, eens_hi = _eval_lole_eens_with_shift(
                res_copt, res_net_load, hi, step_hours, bess, dispatch_mode
            )
            iters += 1
            if eens_hi >= target_eens:
                break
            lo = hi
            hi *= 2.0

        converged = False
        for _ in range(max_iterations):
            if hi - lo <= tolerance_mw:
                converged = True
                break
            mid = 0.5 * (lo + hi)
            _, eens_mid = _eval_lole_eens_with_shift(
                res_copt, res_net_load, mid, step_hours, bess, dispatch_mode
            )
            iters += 1
            if eens_mid < target_eens:
                lo = mid
            else:
                hi = mid
        else:
            converged = (hi - lo) <= tolerance_mw

        elcc_mw = 0.5 * (lo + hi)
        lole_m, eens_m = _eval_lole_eens_with_shift(
            res_copt, res_net_load, elcc_mw, step_hours, bess, dispatch_mode
        )
        return elcc_mw, iters, converged, lole_m, eens_m

    # metric == "lole": handle staircase plateaus cleanly via [lo_root, hi_root]
    # with EENS secondary tie-breaking inside any exact LOLE plateau.
    lole_tol = 1e-12 * target_lole
    eens_tol = 1e-12 * target_eens
    if lole_0 > target_lole + lole_tol or (
        lole_0 >= target_lole - lole_tol and eens_0 >= target_eens - eens_tol
    ):
        return 0.0, 0, True, lole_0, eens_0

    max_lole = len(res_net_load) * step_hours
    if target_lole >= max_lole - lole_tol:
        return _bisect_elcc_root(
            res_copt=res_copt,
            res_net_load=res_net_load,
            step_hours=step_hours,
            bess=bess,
            dispatch_mode=dispatch_mode,
            metric="eens",
            target_lole=target_lole,
            target_eens=target_eens,
            nameplate_mw=nameplate_mw,
            tolerance_mw=tolerance_mw,
            max_iterations=max_iterations,
        )

    hi_bracket = max(nameplate_mw, 1.0)
    iters = 0
    for _ in range(60):
        lole_hi, _ = _eval_lole_eens_with_shift(
            res_copt, res_net_load, hi_bracket, step_hours, bess, dispatch_mode
        )
        iters += 1
        if lole_hi > target_lole + lole_tol:
            break
        hi_bracket *= 2.0

    # Lower root: inf {dL >= 0 : LOLE(dL) >= target_lole - lole_tol}
    a_lo, a_hi = 0.0, hi_bracket
    for _ in range(max_iterations):
        if a_hi - a_lo <= tolerance_mw:
            break
        mid = 0.5 * (a_lo + a_hi)
        lole_mid, _ = _eval_lole_eens_with_shift(
            res_copt, res_net_load, mid, step_hours, bess, dispatch_mode
        )
        iters += 1
        if lole_mid < target_lole - lole_tol:
            a_lo = mid
        else:
            a_hi = mid
    lo_root = 0.5 * (a_lo + a_hi)

    # Upper root: sup {dL >= 0 : LOLE(dL) <= target_lole + lole_tol}
    b_lo, b_hi = lo_root, hi_bracket
    for _ in range(max_iterations):
        if b_hi - b_lo <= tolerance_mw:
            break
        mid = 0.5 * (b_lo + b_hi)
        lole_mid, _ = _eval_lole_eens_with_shift(
            res_copt, res_net_load, mid, step_hours, bess, dispatch_mode
        )
        iters += 1
        if lole_mid <= target_lole + lole_tol:
            b_lo = mid
        else:
            b_hi = mid
    hi_root = 0.5 * (b_lo + b_hi)

    converged = (a_hi - a_lo) <= tolerance_mw and (b_hi - b_lo) <= tolerance_mw

    if hi_root - lo_root <= 2.0 * tolerance_mw:
        elcc_mw = 0.5 * (lo_root + hi_root)
    else:
        # Exact LOLE plateau [lo_root, hi_root]: break ties via strictly monotone EENS.
        _, eens_lo = _eval_lole_eens_with_shift(
            res_copt, res_net_load, lo_root, step_hours, bess, dispatch_mode
        )
        _, eens_hi = _eval_lole_eens_with_shift(
            res_copt, res_net_load, hi_root, step_hours, bess, dispatch_mode
        )
        if eens_lo > target_eens:
            elcc_mw = lo_root
        elif eens_hi < target_eens:
            elcc_mw = hi_root
        else:
            p_lo, p_hi = lo_root, hi_root
            for _ in range(max_iterations):
                if p_hi - p_lo <= tolerance_mw:
                    break
                mid = 0.5 * (p_lo + p_hi)
                _, eens_mid = _eval_lole_eens_with_shift(
                    res_copt, res_net_load, mid, step_hours, bess, dispatch_mode
                )
                iters += 1
                if eens_mid < target_eens:
                    p_lo = mid
                else:
                    p_hi = mid
            elcc_mw = 0.5 * (p_lo + p_hi)

    lole_m, eens_m = _eval_lole_eens_with_shift(
        res_copt, res_net_load, elcc_mw, step_hours, bess, dispatch_mode
    )
    return elcc_mw, iters, converged, lole_m, eens_m


def calculate_elcc(params: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate exact bisected ELCC (MW and % nameplate) for VRE, BESS, firm, or hybrid resources.

    Solves ``metric(Load + Delta_L, Fleet + Resource) == metric(Load, Fleet)`` where
    ``metric`` is either ``"lole"`` (default) or ``"eens"``.

    Args:
        params: Mapping with keys:
            - ``load_mw``: Non-empty gross load profile (MW).
            - ``units`` or ``copt``: Base dispatchable fleet specification.
            - ``step_hours`` (optional float > 0, default 1.0): MTU duration (hours).
            - ``pv_profile_mw`` (optional sequence >= 0) & optional ``pv_nameplate_mw`` (> 0).
            - ``wind_profile_mw`` (optional sequence >= 0) & optional ``wind_nameplate_mw`` (> 0).
            - ``bess`` (optional dict): Duration-limited BESS specification.
            - ``additional_units`` (optional sequence of unit dicts): Added dispatchable/firm units.
            - ``nameplate_mw`` (optional float > 0): Explicit total resource nameplate override.
            - ``metric`` (optional str, default ``"lole"``): ``"lole"`` or ``"eens"``.
            - ``dispatch_mode`` (optional str, default ``"optimal"``): ``"optimal"`` or ``"greedy"``.
            - ``target_lole_hours`` (optional float > 0): If provided, shifts base load first so
              the base system sits at ``target_lole_hours`` before evaluating ELCC.
            - ``tolerance_mw`` (optional float > 0, default 1e-6): Bisection tolerance (MW).
            - ``max_iterations`` (optional int >= 1, default 80): Max bisection iterations.

    Returns:
        Dict with ``metric``, ``elcc_mw``, ``elcc_pct``, ``nameplate_mw``,
        ``base_lole_hours``, ``base_eens_mwh``, ``with_resource_lole_hours``,
        ``with_resource_eens_mwh``, ``matched_lole_hours``, ``matched_eens_mwh``,
        ``base_calibration_shift_mw``, ``iterations``, and ``converged``.
    """
    cfg = _require_mapping(params, "params")
    load_mw = _require_float_sequence(cfg.get("load_mw"), "load_mw")
    horizon = len(load_mw)
    step_hours = _require_float(
        cfg.get("step_hours", _DEFAULT_STEP_HOURS),
        "step_hours",
        min_value=0.0,
        strict_min=True,
    )
    metric = _require_str(cfg.get("metric", "lole"), "metric").lower()
    if metric not in ("lole", "eens"):
        raise ValueError(f"'metric' must be 'lole' or 'eens', got {metric!r}")

    dispatch_mode = _require_str(cfg.get("dispatch_mode", "optimal"), "dispatch_mode")
    if dispatch_mode not in ("optimal", "greedy"):
        raise ValueError(
            f"'dispatch_mode' must be 'optimal' or 'greedy', got {dispatch_mode!r}"
        )

    tolerance_mw = _require_float(
        cfg.get("tolerance_mw", _DEFAULT_ELCC_TOLERANCE_MW),
        "tolerance_mw",
        min_value=0.0,
        strict_min=True,
    )
    max_iterations = _require_int(
        cfg.get("max_iterations", _DEFAULT_ELCC_MAX_ITERATIONS),
        "max_iterations",
        min_value=1,
    )
    base_copt = _resolve_copt(cfg, allow_scalar=False)

    pv_raw = cfg.get("pv_profile_mw")
    wind_raw = cfg.get("wind_profile_mw")
    bess_raw = cfg.get("bess")
    add_units_raw = cfg.get("additional_units")

    if (
        pv_raw is None
        and wind_raw is None
        and bess_raw is None
        and add_units_raw is None
    ):
        raise ValueError(
            "Must provide at least one resource: 'pv_profile_mw', 'wind_profile_mw', "
            "'bess', or 'additional_units'"
        )

    pv_profile = (
        _require_float_sequence(
            pv_raw, "pv_profile_mw", expected_length=horizon, min_value=0.0
        )
        if pv_raw is not None
        else None
    )
    wind_profile = (
        _require_float_sequence(
            wind_raw, "wind_profile_mw", expected_length=horizon, min_value=0.0
        )
        if wind_raw is not None
        else None
    )
    bess = _parse_bess(bess_raw, step_hours) if bess_raw is not None else None
    res_copt = (
        _convolve_additional_units(base_copt, add_units_raw)
        if add_units_raw is not None
        else base_copt
    )

    # Infer or validate nameplate capacity (MW)
    nameplate_parts: list[float] = []
    if pv_profile is not None:
        pv_np = (
            _require_float(
                cfg["pv_nameplate_mw"],
                "pv_nameplate_mw",
                min_value=0.0,
                strict_min=True,
            )
            if cfg.get("pv_nameplate_mw") is not None
            else max(pv_profile)
        )
        nameplate_parts.append(pv_np)
    if wind_profile is not None:
        wind_np = (
            _require_float(
                cfg["wind_nameplate_mw"],
                "wind_nameplate_mw",
                min_value=0.0,
                strict_min=True,
            )
            if cfg.get("wind_nameplate_mw") is not None
            else max(wind_profile)
        )
        nameplate_parts.append(wind_np)
    if bess is not None:
        nameplate_parts.append(bess.power_mw)
    if add_units_raw is not None:
        nameplate_parts.append(res_copt.total_capacity_mw - base_copt.total_capacity_mw)

    if cfg.get("nameplate_mw") is not None:
        nameplate_mw = _require_float(
            cfg["nameplate_mw"], "nameplate_mw", min_value=0.0, strict_min=True
        )
    else:
        nameplate_mw = math.fsum(nameplate_parts)
        if nameplate_mw <= 0.0:
            raise ValueError(
                "Inferred resource nameplate capacity is 0 MW; provide positive output "
                "or explicit 'nameplate_mw'"
            )

    # Optional at-criterion base calibration
    cal_shift_mw = 0.0
    if cfg.get("target_lole_hours") is not None:
        target_lole_cal = _require_float(
            cfg["target_lole_hours"],
            "target_lole_hours",
            min_value=0.0,
            strict_min=True,
        )
        cal_shift_mw = _calibrate_base_load_to_target_lole(
            base_copt,
            load_mw,
            step_hours,
            target_lole_cal,
            tolerance_mw,
            max_iterations,
        )

    calibrated_load = [v + cal_shift_mw for v in load_mw]
    base_lole, base_eens = _eval_lole_eens_with_shift(
        base_copt, calibrated_load, 0.0, step_hours, None, dispatch_mode
    )
    base_metric_val = base_lole if metric == "lole" else base_eens
    if base_metric_val <= 0.0:
        raise ValueError(
            f"Base system has zero reliability risk ({metric}=0.0); cannot bisect "
            "ELCC without positive base risk or 'target_lole_hours'"
        )

    res_net_load: list[float] = []
    for t in range(horizon):
        vre = 0.0
        if pv_profile is not None:
            vre += pv_profile[t]
        if wind_profile is not None:
            vre += wind_profile[t]
        res_net_load.append(calibrated_load[t] - vre)

    with_res_lole, with_res_eens = _eval_lole_eens_with_shift(
        res_copt, res_net_load, 0.0, step_hours, bess, dispatch_mode
    )
    elcc_mw, iters, converged, matched_lole, matched_eens = _bisect_elcc_root(
        res_copt,
        res_net_load,
        step_hours,
        bess,
        dispatch_mode,
        metric,
        base_lole,
        base_eens,
        nameplate_mw,
        tolerance_mw,
        max_iterations,
    )

    return {
        "metric": metric,
        "elcc_mw": elcc_mw,
        "elcc_pct": (elcc_mw / nameplate_mw) * 100.0,
        "nameplate_mw": nameplate_mw,
        "base_lole_hours": base_lole,
        "base_eens_mwh": base_eens,
        "with_resource_lole_hours": with_res_lole,
        "with_resource_eens_mwh": with_res_eens,
        "matched_lole_hours": matched_lole,
        "matched_eens_mwh": matched_eens,
        "base_calibration_shift_mw": cal_shift_mw,
        "iterations": iters,
        "converged": converged,
    }


def calculate_elcc_penetration_curve(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute cumulative and diminishing marginal ELCC across penetration levels.

    Args:
        params: Mapping with keys:
            - ``load_mw``, ``units`` or ``copt``, optional ``step_hours``, ``metric``,
              ``dispatch_mode``, ``target_lole_hours``, ``tolerance_mw``, ``max_iterations``.
            - ``penetration_mw_levels``: Strictly increasing sequence of positive MW levels.
            - Either ``unit_profile_pu`` (per-unit profile in [0, 1] scaled by each MW level)
              OR ``bess_template`` (dict with ``duration_hours`` > 0 and optional efficiency /
              retention / initial_soc_fraction settings scaled by each MW power level).

    Returns:
        Dict with ``metric``, ``points`` (list of cumulative & marginal ELCC dicts),
        and ``is_diminishing_marginal`` (bool).
    """
    cfg = _require_mapping(params, "params")
    load_mw = _require_float_sequence(cfg.get("load_mw"), "load_mw")
    horizon = len(load_mw)
    levels = _require_float_sequence(
        cfg.get("penetration_mw_levels"),
        "penetration_mw_levels",
        min_value=0.0,
        strict_min=True,
    )
    for idx in range(1, len(levels)):
        if levels[idx] <= levels[idx - 1]:
            raise ValueError("'penetration_mw_levels' must be strictly increasing")

    has_pu = cfg.get("unit_profile_pu") is not None
    has_bess = cfg.get("bess_template") is not None
    if has_pu == has_bess:
        raise ValueError("Provide exactly one of 'unit_profile_pu' or 'bess_template'")

    unit_pu = (
        _require_float_sequence(
            cfg["unit_profile_pu"],
            "unit_profile_pu",
            expected_length=horizon,
            min_value=0.0,
            max_value=1.0,
        )
        if has_pu
        else None
    )
    bess_tpl = (
        _require_mapping(cfg["bess_template"], "bess_template") if has_bess else None
    )
    if bess_tpl is not None:
        _require_float(
            bess_tpl.get("duration_hours"),
            "bess_template.duration_hours",
            min_value=0.0,
            strict_min=True,
        )

    copt = _resolve_copt(cfg, allow_scalar=False)
    copt_dict = _copt_to_public_dict(copt)

    common_keys = (
        "step_hours",
        "metric",
        "dispatch_mode",
        "target_lole_hours",
        "tolerance_mw",
        "max_iterations",
    )

    points: list[dict[str, float]] = []
    prev_mw = 0.0
    prev_elcc = 0.0
    metric_used = "lole"
    for level_mw in levels:
        sub_params: dict[str, Any] = {
            "load_mw": load_mw,
            "copt": copt_dict,
            "nameplate_mw": level_mw,
        }
        for key in common_keys:
            if key in cfg and cfg[key] is not None:
                sub_params[key] = cfg[key]
        if unit_pu is not None:
            sub_params["pv_profile_mw"] = [u * level_mw for u in unit_pu]
            sub_params["pv_nameplate_mw"] = level_mw
        else:
            assert bess_tpl is not None
            bess_cfg = dict(bess_tpl)
            bess_cfg["power_mw"] = level_mw
            bess_cfg.pop("energy_mwh", None)
            sub_params["bess"] = bess_cfg

        res = calculate_elcc(sub_params)
        metric_used = str(res["metric"])
        cum_elcc = float(res["elcc_mw"])
        inc_mw = level_mw - prev_mw
        marg_mw = cum_elcc - prev_elcc
        marg_pct = (marg_mw / inc_mw) * 100.0
        points.append(
            {
                "penetration_mw": level_mw,
                "cumulative_elcc_mw": cum_elcc,
                "cumulative_elcc_pct": float(res["elcc_pct"]),
                "incremental_capacity_mw": inc_mw,
                "marginal_elcc_mw": marg_mw,
                "marginal_elcc_pct": marg_pct,
            }
        )
        prev_mw = level_mw
        prev_elcc = cum_elcc

    is_diminishing = all(
        points[i]["marginal_elcc_pct"] <= points[i - 1]["marginal_elcc_pct"] + 1e-4
        for i in range(1, len(points))
    )
    return {
        "metric": metric_used,
        "points": points,
        "is_diminishing_marginal": is_diminishing,
    }


def calculate_portfolio_elcc_synergy(params: Mapping[str, Any]) -> dict[str, Any]:
    """Quantify standalone ELCCs, combined portfolio ELCC, and synergy/diversity bonus.

    Computes:
    ``synergy_bonus_mw = ELCC(Portfolio) - sum(ELCC(component_i))``
    for any combination of at least two of PV, Wind, and BESS.

    Args:
        params: Mapping with ``load_mw``, ``units`` or ``copt``, optional ELCC
            settings (``step_hours``, ``metric``, ``dispatch_mode``,
            ``target_lole_hours``, ``tolerance_mw``, ``max_iterations``), and at
            least two of:
            - ``pv_profile_mw`` (with optional ``pv_nameplate_mw``)
            - ``wind_profile_mw`` (with optional ``wind_nameplate_mw``)
            - ``bess``

    Returns:
        Dict with ``metric``, ``standalone_elcc_mw``, ``standalone_elcc_pct``,
        ``standalone_nameplate_mw``, ``sum_standalone_elcc_mw``,
        ``portfolio_elcc_mw``, ``portfolio_nameplate_mw``, ``portfolio_elcc_pct``,
        ``synergy_bonus_mw``, ``synergy_bonus_pct_of_standalone``, and
        ``synergy_bonus_pct_of_nameplate``.
    """
    cfg = _require_mapping(params, "params")
    load_mw = _require_float_sequence(cfg.get("load_mw"), "load_mw")
    copt = _resolve_copt(cfg, allow_scalar=False)
    copt_dict = _copt_to_public_dict(copt)

    has_pv = cfg.get("pv_profile_mw") is not None
    has_wind = cfg.get("wind_profile_mw") is not None
    has_bess = cfg.get("bess") is not None
    if int(has_pv) + int(has_wind) + int(has_bess) < 2:
        raise ValueError(
            "Portfolio synergy requires at least two of 'pv_profile_mw', "
            "'wind_profile_mw', and 'bess'"
        )

    common_keys = (
        "step_hours",
        "metric",
        "dispatch_mode",
        "target_lole_hours",
        "tolerance_mw",
        "max_iterations",
    )
    base_common: dict[str, Any] = {"load_mw": load_mw, "copt": copt_dict}
    for key in common_keys:
        if key in cfg and cfg[key] is not None:
            base_common[key] = cfg[key]

    standalone_elcc_mw: dict[str, float] = {}
    standalone_elcc_pct: dict[str, float] = {}
    standalone_nameplate_mw: dict[str, float] = {}

    portfolio_params: dict[str, Any] = dict(base_common)
    metric_used = "lole"

    if has_pv:
        pv_params = dict(base_common)
        pv_params["pv_profile_mw"] = cfg["pv_profile_mw"]
        portfolio_params["pv_profile_mw"] = cfg["pv_profile_mw"]
        if cfg.get("pv_nameplate_mw") is not None:
            pv_params["pv_nameplate_mw"] = cfg["pv_nameplate_mw"]
            portfolio_params["pv_nameplate_mw"] = cfg["pv_nameplate_mw"]
        pv_res = calculate_elcc(pv_params)
        metric_used = str(pv_res["metric"])
        standalone_elcc_mw["pv"] = float(pv_res["elcc_mw"])
        standalone_elcc_pct["pv"] = float(pv_res["elcc_pct"])
        standalone_nameplate_mw["pv"] = float(pv_res["nameplate_mw"])

    if has_wind:
        wind_params = dict(base_common)
        wind_params["wind_profile_mw"] = cfg["wind_profile_mw"]
        portfolio_params["wind_profile_mw"] = cfg["wind_profile_mw"]
        if cfg.get("wind_nameplate_mw") is not None:
            wind_params["wind_nameplate_mw"] = cfg["wind_nameplate_mw"]
            portfolio_params["wind_nameplate_mw"] = cfg["wind_nameplate_mw"]
        wind_res = calculate_elcc(wind_params)
        metric_used = str(wind_res["metric"])
        standalone_elcc_mw["wind"] = float(wind_res["elcc_mw"])
        standalone_elcc_pct["wind"] = float(wind_res["elcc_pct"])
        standalone_nameplate_mw["wind"] = float(wind_res["nameplate_mw"])

    if has_bess:
        bess_params = dict(base_common)
        bess_params["bess"] = cfg["bess"]
        portfolio_params["bess"] = cfg["bess"]
        bess_res = calculate_elcc(bess_params)
        metric_used = str(bess_res["metric"])
        standalone_elcc_mw["bess"] = float(bess_res["elcc_mw"])
        standalone_elcc_pct["bess"] = float(bess_res["elcc_pct"])
        standalone_nameplate_mw["bess"] = float(bess_res["nameplate_mw"])

    portfolio_res = calculate_elcc(portfolio_params)
    sum_standalone = math.fsum(standalone_elcc_mw.values())
    portfolio_elcc = float(portfolio_res["elcc_mw"])
    portfolio_np = float(portfolio_res["nameplate_mw"])
    synergy_mw = portfolio_elcc - sum_standalone

    return {
        "metric": metric_used,
        "standalone_elcc_mw": standalone_elcc_mw,
        "standalone_elcc_pct": standalone_elcc_pct,
        "standalone_nameplate_mw": standalone_nameplate_mw,
        "sum_standalone_elcc_mw": sum_standalone,
        "portfolio_elcc_mw": portfolio_elcc,
        "portfolio_nameplate_mw": portfolio_np,
        "portfolio_elcc_pct": float(portfolio_res["elcc_pct"]),
        "synergy_bonus_mw": synergy_mw,
        "synergy_bonus_pct_of_standalone": (
            (synergy_mw / sum_standalone) * 100.0 if sum_standalone > 0.0 else 0.0
        ),
        "synergy_bonus_pct_of_nameplate": (
            (synergy_mw / portfolio_np) * 100.0 if portfolio_np > 0.0 else 0.0
        ),
    }
