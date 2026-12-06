"""KPI calculations for native TROEF-style LEC runs."""

from __future__ import annotations

import math
import numbers
from collections.abc import Iterable, Sequence

from app.services.calculations.troef_lec_solver import LECDispatchResult


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round_clean(value: float, ndigits: int) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Computed KPI value must be finite, got {value!r}")
    return _clean_zero(round(value, ndigits))


def _coerce_finite_float(
    value: object,
    name: str,
    *,
    allow_negative: bool = True,
    strictly_positive: bool = False,
) -> float:
    if (
        isinstance(value, bool)
        or type(value).__name__ == "bool_"
        or not isinstance(value, numbers.Real)
    ):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite real number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be strictly positive, got {numeric!r}")
    if not allow_negative and numeric < 0.0:
        raise ValueError(f"{name} must be non-negative, got {numeric!r}")
    return _clean_zero(numeric)


def _validate_series(
    values: object,
    *,
    name: str,
    expected_len: int | None = None,
    require_non_empty: bool = True,
    allow_negative: bool = False,
    strictly_positive: bool = False,
) -> list[float]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence")
    if require_non_empty and len(values) == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and len(values) != expected_len:
        raise ValueError(
            f"{name} length {len(values)} does not match expected {expected_len}"
        )
    return [
        _coerce_finite_float(
            item,
            f"{name}[{idx}]",
            allow_negative=allow_negative,
            strictly_positive=strictly_positive,
        )
        for idx, item in enumerate(values)
    ]


def _fsum_finite(values: Iterable[float], name: str) -> float:
    terms: list[float] = []
    for item in values:
        if not math.isfinite(item):
            raise ValueError(f"{name} contains non-finite intermediate value")
        terms.append(item)
    try:
        total = math.fsum(terms)
    except OverflowError as exc:
        raise ValueError(f"{name} overflowed to non-finite value") from exc
    if not math.isfinite(total):
        raise ValueError(f"{name} overflowed to non-finite value")
    return _clean_zero(total)


def _safe_ratio(numerator: float, denominator: float) -> float:
    if not math.isfinite(numerator) or not math.isfinite(denominator):
        raise ValueError("Ratio inputs must be finite")
    if denominator <= 0.0:
        return 0.0
    ratio = numerator / denominator
    if not math.isfinite(ratio):
        raise ValueError("Ratio computation overflowed")
    return _clean_zero(max(0.0, min(1.0, ratio)))


def compute_lec_kpis(result: LECDispatchResult) -> dict[str, float | int]:
    if not isinstance(result, LECDispatchResult):
        raise ValueError("result must be an LECDispatchResult instance")

    ps_limit_kw = _coerce_finite_float(
        result.ps_limit_kw, "ps_limit_kw", allow_negative=False
    )

    ps_imp = _validate_series(result.ps_imp, name="ps_imp")
    horizon = len(ps_imp)
    ps_exp = _validate_series(result.ps_exp, name="ps_exp", expected_len=horizon)
    p_sc = _validate_series(result.p_sc, name="p_sc", expected_len=horizon)
    lec_pv_ori = _validate_series(
        result.lec_pv_ori, name="lec_pv_ori", expected_len=horizon
    )
    lec_pv_actual = _validate_series(
        result.lec_pv_actual, name="lec_pv_actual", expected_len=horizon
    )
    lec_pd_ori = _validate_series(
        result.lec_pd_ori, name="lec_pd_ori", expected_len=horizon
    )
    lec_pd_actual = _validate_series(
        result.lec_pd_actual, name="lec_pd_actual", expected_len=horizon
    )
    lec_pess_ch_sum = _validate_series(
        result.lec_pess_ch_sum, name="lec_pess_ch_sum", expected_len=horizon
    )
    lec_pess_dis_sum = _validate_series(
        result.lec_pess_dis_sum, name="lec_pess_dis_sum", expected_len=horizon
    )
    prices = _validate_series(
        result.prices_eur_kwh,
        name="prices_eur_kwh",
        expected_len=horizon,
        allow_negative=True,
    )
    co2_factors = _validate_series(
        result.co2_factor_kg_kwh, name="co2_factor_kg_kwh", expected_len=horizon
    )
    delta_t = _validate_series(
        result.delta_t_hours,
        name="delta_t_hours",
        expected_len=horizon,
        strictly_positive=True,
    )

    battery_caps = _validate_series(
        result.battery_capacity_kwh_by_bus,
        name="battery_capacity_kwh_by_bus",
        require_non_empty=False,
    )
    e_cycles = _validate_series(
        result.e_cycle_by_bus,
        name="e_cycle_by_bus",
        expected_len=len(battery_caps),
        require_non_empty=False,
    )

    total_p_sc = _fsum_finite(p_sc, "total_p_sc")
    total_pv = _fsum_finite(lec_pv_actual, "total_pv")
    total_demand = _fsum_finite(lec_pd_actual, "total_demand")
    total_throughput = _fsum_finite([*lec_pess_ch_sum, *lec_pess_dis_sum], "throughput")
    total_battery_cycle_capacity = _fsum_finite(
        (cap * cycle for cap, cycle in zip(battery_caps, e_cycles, strict=True)),
        "total_battery_cycle_capacity",
    )
    total_capacity = _fsum_finite(battery_caps, "total_capacity")

    cost = _fsum_finite(
        (
            dt * price * (imp - exp)
            for dt, price, imp, exp in zip(delta_t, prices, ps_imp, ps_exp, strict=True)
        ),
        "cost",
    )
    co2 = _fsum_finite(
        (
            dt * factor * imp
            for dt, factor, imp in zip(delta_t, co2_factors, ps_imp, strict=True)
        ),
        "co2",
    )

    net_original = [
        abs(demand - pv) for demand, pv in zip(lec_pd_ori, lec_pv_ori, strict=True)
    ]
    actual_exchange = [imp + exp for imp, exp in zip(ps_imp, ps_exp, strict=True)]
    if not all(math.isfinite(v) for v in actual_exchange):
        raise ValueError("actual_exchange overflowed to non-finite value")

    peak_count = sum(1 for value in actual_exchange if value > ps_limit_kw)
    peak_count_ori = sum(1 for value in net_original if value > ps_limit_kw)
    peak_kwh = _fsum_finite(
        (
            max(0.0, value - ps_limit_kw) * dt
            for value, dt in zip(actual_exchange, delta_t, strict=True)
        ),
        "peak_kwh",
    )
    peak_kwh_ori = _fsum_finite(
        (
            max(0.0, value - ps_limit_kw) * dt
            for value, dt in zip(net_original, delta_t, strict=True)
        ),
        "peak_kwh_ori",
    )

    bess_used = _safe_ratio(total_throughput, total_battery_cycle_capacity)

    return {
        "sc": _round_clean(_safe_ratio(total_p_sc, total_pv), 4),
        "ss": _round_clean(_safe_ratio(total_p_sc, total_demand), 4),
        "bess": _round_clean(bess_used, 4),
        "fp": _round_clean(max(0.0, 1.0 - bess_used), 4),
        "cap": _round_clean(total_capacity, 4),
        "cost": _round_clean(cost, 2),
        "co2": _round_clean(co2, 2),
        "peak_count": peak_count,
        "peak_count_ori": peak_count_ori,
        "peak_delta": peak_count_ori - peak_count,
        "peak_kwh": _round_clean(peak_kwh, 4),
        "peak_kwh_ori": _round_clean(peak_kwh_ori, 4),
        "peak_kwh_delta": _round_clean(peak_kwh_ori - peak_kwh, 4),
    }
