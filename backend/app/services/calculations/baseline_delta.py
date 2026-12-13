"""Baseline-delta KPI comparison and committed-schedule BRP imbalance helpers.

Pure calculation module: zero database, ORM, FastAPI, or network imports.
All public functions follow strict dict-in / dict-out contracts with full
Python type annotations.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from app.services.calculations.flexibility_market import (
    settle_brp_imbalance_and_valuation,
)

# Canonical KPI metric names -> accepted source key aliases (ordered by priority).
_BASELINE_DELTA_METRICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("total_cost_eur", ("total_cost_eur", "total_cost")),
    ("peak_import_kw", ("peak_import_kw", "peak_demand_kw")),
    ("total_import_kwh", ("total_import_kwh", "grid_import_kwh")),
    ("total_export_kwh", ("total_export_kwh", "grid_export_kwh")),
    ("self_sufficiency_pct", ("self_sufficiency_pct",)),
    ("self_consumption_pct", ("self_consumption_pct",)),
    ("co2_kg", ("co2_kg", "co2_emissions_kg")),
)

_DEFAULT_SHORT_PRICE_EUR_MWH: float = 120.0
_DEFAULT_LONG_PRICE_EUR_MWH: float = 40.0
_DEFAULT_TIMESTEP_MINUTES: float = 60.0
_DEFAULT_ADHERENCE_TOLERANCE_KW: float = 0.01


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _round2(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Metric overflowed to non-finite float ({value!r})")
    return _normalize_zero(round(value, 2))


def _round4(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Metric overflowed to non-finite float ({value!r})")
    return _normalize_zero(round(value, 4))


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be > 0 (got {numeric})")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {numeric})")
    return _normalize_zero(numeric)


def _require_float_series(
    values: Any,
    name: str,
    *,
    allow_empty: bool = False,
) -> list[float]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if not allow_empty and len(values) == 0:
        raise ValueError(f"{name} must not be empty")
    return [
        _require_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(values)
    ]


def _resolve_price_input(
    raw: Any,
    n: int,
    name: str,
    default: float,
) -> float | list[float]:
    if raw is None:
        return default
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return _require_finite_float(raw, name)
    series = _require_float_series(raw, name)
    if len(series) != n:
        raise ValueError(f"{name} length ({len(series)}) must match horizon ({n})")
    return series


def _extract_metric_value(
    kpis: Mapping[str, Any],
    aliases: tuple[str, ...],
    label: str,
    metric_name: str,
) -> float:
    for key in aliases:
        if key in kpis and kpis[key] is not None:
            return _require_finite_float(kpis[key], f"{label}.{key}")
    return 0.0


def _compute_delta_entry(baseline: float, candidate: float) -> dict[str, float | None]:
    delta_abs = candidate - baseline
    if baseline != 0.0:
        delta_pct: float | None = _round2((delta_abs / abs(baseline)) * 100.0)
    elif candidate == 0.0:
        delta_pct = 0.0
    else:
        delta_pct = None
    return {
        "baseline": _round4(baseline),
        "candidate": _round4(candidate),
        "delta_abs": _round4(delta_abs),
        "delta_pct": delta_pct,
    }


def _savings_pct(baseline: float, savings_abs: float) -> float | None:
    if baseline != 0.0:
        return _round2((savings_abs / abs(baseline)) * 100.0)
    if savings_abs == 0.0:
        return 0.0
    return None


def compute_schedule_imbalance(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute per-interval schedule deviation, imbalance volume, and BRP settlement.

    Wraps :func:`app.services.calculations.flexibility_market.settle_brp_imbalance_and_valuation`
    using signed ENTSO-E EBGL dual pricing:
    - ``deviation_kw[t] = actual_net_grid_kw[t] - committed_schedule_kw[t]``
    - ``deviation_kw[t] > 0`` (short: withdrew more / exported less than committed)
      accumulates into ``positive_imbalance_kwh`` and settles at
      ``imbalance_short_price_eur_mwh``.
    - ``deviation_kw[t] < 0`` (long: withdrew less / exported more than committed)
      accumulates into ``negative_imbalance_kwh`` (stored as non-negative magnitude)
      and settles at ``imbalance_long_price_eur_mwh``.
    - ``net_imbalance_settlement_eur = imbalance_cost_eur - imbalance_revenue_eur``
      (positive = net settlement cost; negative = net settlement credit).
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping/dict")

    committed = _require_float_series(
        payload.get("committed_schedule_kw"),
        "committed_schedule_kw",
    )
    actual = _require_float_series(
        payload.get("actual_net_grid_kw"),
        "actual_net_grid_kw",
    )
    if len(committed) != len(actual):
        raise ValueError(
            f"committed_schedule_kw length ({len(committed)}) must match "
            f"actual_net_grid_kw length ({len(actual)})"
        )
    n = len(committed)

    timestep_minutes = _require_finite_float(
        payload.get("timestep_minutes", _DEFAULT_TIMESTEP_MINUTES),
        "timestep_minutes",
        strictly_positive=True,
    )
    adherence_tolerance_kw = _require_finite_float(
        payload.get("adherence_tolerance_kw", _DEFAULT_ADHERENCE_TOLERANCE_KW),
        "adherence_tolerance_kw",
        min_value=0.0,
    )

    short_price = _resolve_price_input(
        payload.get("imbalance_short_price_eur_mwh"),
        n,
        "imbalance_short_price_eur_mwh",
        _DEFAULT_SHORT_PRICE_EUR_MWH,
    )
    long_price = _resolve_price_input(
        payload.get("imbalance_long_price_eur_mwh"),
        n,
        "imbalance_long_price_eur_mwh",
        _DEFAULT_LONG_PRICE_EUR_MWH,
    )

    brp = settle_brp_imbalance_and_valuation(
        {
            "committed_schedule_kw": committed,
            "actual_net_grid_kw": actual,
            "imbalance_shortage_price_eur_per_mwh": short_price,
            "imbalance_surplus_price_eur_per_mwh": long_price,
            "timestep_minutes": timestep_minutes,
            "settlement_mode": "signed_ebgl",
        }
    )

    dt_hours = timestep_minutes / 60.0
    short_series = short_price if isinstance(short_price, list) else [short_price] * n
    long_series = long_price if isinstance(long_price, list) else [long_price] * n

    pos_kwh_terms: list[float] = []
    neg_kwh_terms: list[float] = []
    committed_abs_kwh_terms: list[float] = []
    cost_terms: list[float] = []
    revenue_terms: list[float] = []
    deviations: list[float] = []
    intervals: list[dict[str, float | int]] = []
    max_abs_dev_kw = 0.0
    within_tol_count = 0

    for t in range(n):
        dev_kw = actual[t] - committed[t]
        abs_dev = abs(dev_kw)
        if abs_dev > max_abs_dev_kw:
            max_abs_dev_kw = abs_dev
        if abs_dev <= adherence_tolerance_kw:
            within_tol_count += 1

        signed_kwh = dev_kw * dt_hours
        if signed_kwh >= 0.0:
            pos_kwh_terms.append(signed_kwh)
            settlement_eur = signed_kwh * (short_series[t] / 1000.0)
        else:
            neg_kwh_terms.append(-signed_kwh)
            settlement_eur = signed_kwh * (long_series[t] / 1000.0)

        if settlement_eur >= 0.0:
            cost_terms.append(settlement_eur)
        else:
            revenue_terms.append(-settlement_eur)

        committed_abs_kwh_terms.append(abs(committed[t]) * dt_hours)
        deviations.append(_round4(dev_kw))
        intervals.append(
            {
                "step": t,
                "committed_kw": _round4(committed[t]),
                "actual_kw": _round4(actual[t]),
                "deviation_kw": _round4(dev_kw),
                "imbalance_kwh": _round4(signed_kwh),
                "settlement_eur": _round4(settlement_eur),
            }
        )

    positive_imbalance_kwh = math.fsum(pos_kwh_terms)
    negative_imbalance_kwh = math.fsum(neg_kwh_terms)
    total_imbalance_volume_kwh = positive_imbalance_kwh + negative_imbalance_kwh
    net_imbalance_kwh = positive_imbalance_kwh - negative_imbalance_kwh

    imbalance_cost_eur = math.fsum(cost_terms)
    imbalance_revenue_eur = math.fsum(revenue_terms)
    net_imbalance_settlement_eur = imbalance_cost_eur - imbalance_revenue_eur

    committed_volume_kwh = math.fsum(committed_abs_kwh_terms)
    if committed_volume_kwh > 0.0:
        adherence_pct = max(
            0.0,
            min(
                100.0, (1.0 - total_imbalance_volume_kwh / committed_volume_kwh) * 100.0
            ),
        )
    elif total_imbalance_volume_kwh == 0.0:
        adherence_pct = 100.0
    else:
        adherence_pct = 0.0

    intervals_within_tolerance_pct = (within_tol_count / n) * 100.0

    return {
        "horizon_steps": n,
        "timestep_minutes": _round4(timestep_minutes),
        "dt_hours": _round4(dt_hours),
        "deviation_kw": deviations,
        "positive_imbalance_kwh": _round4(positive_imbalance_kwh),
        "negative_imbalance_kwh": _round4(negative_imbalance_kwh),
        "total_imbalance_volume_kwh": _round4(total_imbalance_volume_kwh),
        "net_imbalance_kwh": _round4(net_imbalance_kwh),
        "imbalance_cost_eur": _round4(imbalance_cost_eur),
        "imbalance_revenue_eur": _round4(imbalance_revenue_eur),
        "net_imbalance_settlement_eur": _round4(net_imbalance_settlement_eur),
        "brp_settlement_cost_eur": _round4(float(brp["imbalance_cost_eur"])),
        "schedule_adherence_pct": _round2(adherence_pct),
        "intervals_within_tolerance_pct": _round2(intervals_within_tolerance_pct),
        "max_abs_deviation_kw": _round4(max_abs_dev_kw),
        "intervals": intervals,
    }


def compute_baseline_delta_kpis(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute baseline-vs-candidate KPI deltas and optional schedule imbalance.

    Args:
        payload: Dict with keys:
            - ``baseline_kpis``: mapping of baseline simulation KPIs.
            - ``candidate_kpis``: mapping of candidate simulation KPIs.
            - ``committed_schedule_kw``: optional sequence[float] (kW).
            - ``actual_net_grid_kw``: optional sequence[float] (kW).
            - ``imbalance_short_price_eur_mwh``: optional float or sequence[float].
            - ``imbalance_long_price_eur_mwh``: optional float or sequence[float].
            - ``timestep_minutes``: optional positive float (default 60.0).

    Returns:
        Dict containing per-metric deltas across the 7 canonical KPIs,
        executive summary savings/reductions, and optional ``imbalance`` dict.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be a mapping/dict")

    baseline_kpis = payload.get("baseline_kpis")
    candidate_kpis = payload.get("candidate_kpis")
    if not isinstance(baseline_kpis, Mapping):
        raise ValueError("baseline_kpis must be a mapping/dict")
    if not isinstance(candidate_kpis, Mapping):
        raise ValueError("candidate_kpis must be a mapping/dict")

    metrics: dict[str, dict[str, float | None]] = {}
    extracted_baseline: dict[str, float] = {}
    extracted_candidate: dict[str, float] = {}

    for metric_name, aliases in _BASELINE_DELTA_METRICS:
        b_val = _extract_metric_value(
            baseline_kpis, aliases, "baseline_kpis", metric_name
        )
        c_val = _extract_metric_value(
            candidate_kpis, aliases, "candidate_kpis", metric_name
        )
        extracted_baseline[metric_name] = b_val
        extracted_candidate[metric_name] = c_val
        metrics[metric_name] = _compute_delta_entry(b_val, c_val)

    cost_savings_eur = (
        extracted_baseline["total_cost_eur"] - extracted_candidate["total_cost_eur"]
    )
    peak_reduction_kw = (
        extracted_baseline["peak_import_kw"] - extracted_candidate["peak_import_kw"]
    )
    co2_reduction_kg = extracted_baseline["co2_kg"] - extracted_candidate["co2_kg"]
    ss_delta_pp = (
        extracted_candidate["self_sufficiency_pct"]
        - extracted_baseline["self_sufficiency_pct"]
    )
    sc_delta_pp = (
        extracted_candidate["self_consumption_pct"]
        - extracted_baseline["self_consumption_pct"]
    )

    summary: dict[str, float | None] = {
        "cost_savings_eur": _round4(cost_savings_eur),
        "cost_savings_pct": _savings_pct(
            extracted_baseline["total_cost_eur"], cost_savings_eur
        ),
        "peak_reduction_kw": _round4(peak_reduction_kw),
        "peak_reduction_pct": _savings_pct(
            extracted_baseline["peak_import_kw"], peak_reduction_kw
        ),
        "co2_reduction_kg": _round4(co2_reduction_kg),
        "co2_reduction_pct": _savings_pct(
            extracted_baseline["co2_kg"], co2_reduction_kg
        ),
        "self_sufficiency_delta_pp": _round2(ss_delta_pp),
        "self_consumption_delta_pp": _round2(sc_delta_pp),
    }

    committed = payload.get("committed_schedule_kw")
    actual = payload.get("actual_net_grid_kw")
    imbalance: dict[str, Any] | None = None
    if committed is not None and actual is not None:
        imbalance = compute_schedule_imbalance(
            {
                "committed_schedule_kw": committed,
                "actual_net_grid_kw": actual,
                "imbalance_short_price_eur_mwh": payload.get(
                    "imbalance_short_price_eur_mwh", _DEFAULT_SHORT_PRICE_EUR_MWH
                ),
                "imbalance_long_price_eur_mwh": payload.get(
                    "imbalance_long_price_eur_mwh", _DEFAULT_LONG_PRICE_EUR_MWH
                ),
                "timestep_minutes": payload.get(
                    "timestep_minutes", _DEFAULT_TIMESTEP_MINUTES
                ),
            }
        )

    return {
        "metrics": metrics,
        "summary": summary,
        "imbalance": imbalance,
    }
