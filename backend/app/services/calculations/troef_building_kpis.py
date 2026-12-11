"""TROEF building KPI computation.

All KPIs are computed from yearly hourly arrays and dispatch results.
Formulas derived from TROEF Yearly_SC_SS_calculation.py and platform conventions.

This module is pure — no I/O, no DB, dict/array in and KpiResult out.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from app.services.calculations.troef_building_solver import DailyDispatchResult

# Approximate grid energy price [EUR/kWh] used for Cost KPI.
# Matches the TROEF platform default tariff for the Netherlands.
_DEFAULT_ENERGY_PRICE_EUR_PER_KWH = 0.22


@dataclass
class KpiResult:
    """Annual KPI summary for a single TROEF building simulation run."""

    SC: float  # Self-Consumption rate [0..1] — share of PV consumed locally
    SS: float  # Self-Sufficiency rate [0..1] — share of demand met locally
    BESS: float  # Battery utilisation [0..1] — avg daily throughput / capacity
    FP: float  # Flexibility Provision [0..1] — unused battery capacity fraction
    Cap: float  # Effective installed battery capacity [kWh]
    Cost: float  # Annual grid energy cost [EUR]


@dataclass
class TroefKpiResult:
    """KPI summary using lower-case field names for the high-level API."""

    sc: float  # Self-Consumption ratio: (PV − export) / PV
    ss: float  # Self-Sufficiency ratio: (demand − import) / demand
    bess: float  # BESS utilisation: total_charge / (bat_cap × 365)
    fp: float  # Flexibility Potential: peak_import / mean_import
    cap: float  # Capacity factor: mean_pv / max_pv  (0 if no PV)
    cost: float  # Net energy cost [EUR]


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
) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(
        value, (int, float, np.integer, np.floating, numbers.Real)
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
    if not allow_negative and numeric < 0.0:
        raise ValueError(f"{name} must be non-negative, got {numeric!r}")
    return _clean_zero(numeric)


def _validate_1d_series(
    values: object,
    name: str,
    *,
    expected_len: int | None = None,
    allow_negative: bool = False,
) -> list[float]:
    if isinstance(values, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a 1-D numeric sequence or array")
    if isinstance(values, np.ndarray):
        if values.ndim != 1:
            raise ValueError(f"{name} must be 1-D, got {values.ndim}-D")
        if values.size == 0:
            raise ValueError(f"{name} must be non-empty")
        if values.dtype == np.bool_:
            raise ValueError(f"{name} must not have boolean dtype")
        items: Sequence[object] = values.tolist()
    elif isinstance(values, Sequence):
        if len(values) == 0:
            raise ValueError(f"{name} must be non-empty")
        items = values
    else:
        raise ValueError(f"{name} must be a 1-D numeric sequence or array")

    if expected_len is not None and len(items) != expected_len:
        raise ValueError(
            f"{name} length {len(items)} does not match expected {expected_len}"
        )
    return [
        _coerce_finite_float(item, f"{name}[{idx}]", allow_negative=allow_negative)
        for idx, item in enumerate(items)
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


def _compute_kpis_legacy(
    demand: Sequence[float] | np.ndarray,
    pv: Sequence[float] | np.ndarray,
    results: Sequence[DailyDispatchResult],
    *,
    bat_cap_kwh: float,
    energy_price: float = _DEFAULT_ENERGY_PRICE_EUR_PER_KWH,
) -> KpiResult:
    """Original compute_kpis logic — returns uppercase-field KpiResult."""
    demand_vals = _validate_1d_series(demand, "demand", allow_negative=False)
    horizon = len(demand_vals)
    pv_vals = _validate_1d_series(pv, "pv", expected_len=horizon, allow_negative=False)

    if isinstance(results, (str, bytes, bytearray)) or not isinstance(
        results, Sequence
    ):
        raise ValueError("results must be a non-empty sequence of DailyDispatchResult")
    if len(results) == 0:
        raise ValueError("results must be a non-empty sequence of DailyDispatchResult")

    bat_cap = _coerce_finite_float(bat_cap_kwh, "bat_cap_kwh", allow_negative=False)
    price = _coerce_finite_float(energy_price, "energy_price", allow_negative=True)

    p_exp_year: list[float] = []
    p_imp_year: list[float] = []
    b_ch_year: list[float] = []
    b_dis_year: list[float] = []
    for idx, day_result in enumerate(results):
        if not isinstance(day_result, DailyDispatchResult):
            raise ValueError(f"results[{idx}] must be a DailyDispatchResult instance")
        day_exp = _validate_1d_series(
            day_result.P_exp, f"results[{idx}].P_exp", allow_negative=False
        )
        day_len = len(day_exp)
        day_imp = _validate_1d_series(
            day_result.P_imp,
            f"results[{idx}].P_imp",
            expected_len=day_len,
            allow_negative=False,
        )
        day_ch = _validate_1d_series(
            day_result.B_ch_est,
            f"results[{idx}].B_ch_est",
            expected_len=day_len,
            allow_negative=False,
        )
        day_dis = _validate_1d_series(
            day_result.B_dis_est,
            f"results[{idx}].B_dis_est",
            expected_len=day_len,
            allow_negative=False,
        )
        _validate_1d_series(
            day_result.SOC,
            f"results[{idx}].SOC",
            expected_len=day_len,
            allow_negative=False,
        )
        p_exp_year.extend(day_exp)
        p_imp_year.extend(day_imp)
        b_ch_year.extend(day_ch)
        b_dis_year.extend(day_dis)

    if len(p_exp_year) != horizon:
        raise ValueError(
            f"Total dispatch length ({len(p_exp_year)}) does not match "
            f"demand/pv length ({horizon})"
        )

    total_pv = _fsum_finite(pv_vals, "total_pv")
    total_demand = _fsum_finite(demand_vals, "total_demand")
    total_export = _fsum_finite(p_exp_year, "total_export")
    total_import = _fsum_finite(p_imp_year, "total_import")
    total_throughput = _fsum_finite([*b_ch_year, *b_dis_year], "total_throughput")

    # SC = PV consumed locally / total PV generated
    if total_pv > 0.0:
        sc = _clean_zero(max(0.0, min(1.0, (total_pv - total_export) / total_pv)))
    else:
        sc = 0.0

    # SS = demand met locally / total demand
    if total_demand > 0.0:
        ss = _clean_zero(
            max(0.0, min(1.0, (total_demand - total_import) / total_demand))
        )
    else:
        ss = 0.0

    # BESS utilisation = annual battery throughput / (2 * cap * 365)
    if bat_cap > 0.0:
        bess = _clean_zero(min(1.0, (total_throughput / bat_cap) / 730.0))
    else:
        bess = 0.0

    fp = _clean_zero(max(0.0, 1.0 - bess))
    cap = _clean_zero(bat_cap)
    cost = total_import * price
    if not math.isfinite(cost):
        raise ValueError("Computed annual cost overflowed to non-finite")
    cost = _clean_zero(cost)

    return KpiResult(SC=sc, SS=ss, BESS=bess, FP=fp, Cap=cap, Cost=cost)


def _compute_kpis_new(
    *,
    pv: Sequence[float] | np.ndarray,
    p_export: Sequence[float] | np.ndarray,
    demand: Sequence[float] | np.ndarray,
    p_import: Sequence[float] | np.ndarray,
    bat_cap: float,
    b_charge: Sequence[float] | np.ndarray | None = None,
    prices_import: Sequence[float] | np.ndarray | None = None,
    prices_export: Sequence[float] | np.ndarray | None = None,
) -> TroefKpiResult:
    """New-API KPI computation — returns lowercase-field TroefKpiResult."""
    pv_vals = _validate_1d_series(pv, "pv", allow_negative=False)
    horizon = len(pv_vals)
    p_exp_vals = _validate_1d_series(
        p_export, "p_export", expected_len=horizon, allow_negative=False
    )
    demand_vals = _validate_1d_series(
        demand, "demand", expected_len=horizon, allow_negative=False
    )
    p_imp_vals = _validate_1d_series(
        p_import, "p_import", expected_len=horizon, allow_negative=False
    )
    cap_kwh = _coerce_finite_float(bat_cap, "bat_cap", allow_negative=False)

    b_charge_vals = (
        _validate_1d_series(
            b_charge, "b_charge", expected_len=horizon, allow_negative=False
        )
        if b_charge is not None
        else None
    )

    if (prices_import is None) != (prices_export is None):
        raise ValueError(
            "prices_import and prices_export must both be provided or both be None"
        )
    imp_price_vals = (
        _validate_1d_series(
            prices_import, "prices_import", expected_len=horizon, allow_negative=True
        )
        if prices_import is not None
        else None
    )
    exp_price_vals = (
        _validate_1d_series(
            prices_export, "prices_export", expected_len=horizon, allow_negative=True
        )
        if prices_export is not None
        else None
    )

    total_pv = _fsum_finite(pv_vals, "total_pv")
    total_export = _fsum_finite(p_exp_vals, "total_export")
    total_demand = _fsum_finite(demand_vals, "total_demand")
    total_import = _fsum_finite(p_imp_vals, "total_import")

    sc = (
        max(0.0, min(1.0, (total_pv - total_export) / total_pv))
        if total_pv > 0.0
        else 0.0
    )
    ss = (
        max(0.0, min(1.0, (total_demand - total_import) / total_demand))
        if total_demand > 0.0
        else 0.0
    )

    if cap_kwh > 0.0 and b_charge_vals is not None:
        total_charge = _fsum_finite(b_charge_vals, "total_charge")
        bess = (total_charge / cap_kwh) / 365.0
    else:
        bess = 0.0

    mean_import = total_import / horizon
    peak_import = max(p_imp_vals)
    fp = peak_import / mean_import if mean_import > 0.0 else 0.0

    mean_pv = total_pv / horizon
    max_pv = max(pv_vals)
    cap = mean_pv / max_pv if max_pv > 0.0 else 0.0

    if imp_price_vals is not None and exp_price_vals is not None:
        cost = _fsum_finite(
            [
                *(
                    imp * price
                    for imp, price in zip(p_imp_vals, imp_price_vals, strict=True)
                ),
                *(
                    -(exp * price)
                    for exp, price in zip(p_exp_vals, exp_price_vals, strict=True)
                ),
            ],
            "cost",
        )
    else:
        cost = 0.0

    return TroefKpiResult(
        sc=_round_clean(sc, 4),
        ss=_round_clean(ss, 4),
        bess=_round_clean(bess, 4),
        fp=_round_clean(fp, 4),
        cap=_round_clean(cap, 4),
        cost=_round_clean(cost, 2),
    )


def compute_kpis(
    demand: Sequence[float] | np.ndarray | None = None,
    pv: Sequence[float] | np.ndarray | None = None,
    results: Sequence[DailyDispatchResult] | None = None,
    *,
    bat_cap_kwh: float | None = None,
    energy_price: float = _DEFAULT_ENERGY_PRICE_EUR_PER_KWH,
    # New-API keyword arguments
    p_export: Sequence[float] | np.ndarray | None = None,
    p_import: Sequence[float] | np.ndarray | None = None,
    bat_cap: float | None = None,
    b_charge: Sequence[float] | np.ndarray | None = None,
    prices_import: Sequence[float] | np.ndarray | None = None,
    prices_export: Sequence[float] | np.ndarray | None = None,
) -> KpiResult | TroefKpiResult:
    """Compute annual KPIs from hourly profiles and dispatch results.

    Supports two calling conventions:

    **Legacy API** (returns :class:`KpiResult` with upper-case fields)::

        compute_kpis(demand, pv, results, bat_cap_kwh=10.0)

    **New API** (returns :class:`TroefKpiResult` with lower-case fields)::

        compute_kpis(
            pv=pv, p_export=p_export,
            demand=demand, p_import=p_import,
            bat_cap=0.0,
        )

    The dispatch is based on whether ``p_export`` is supplied as a keyword
    argument — if so the new API is used; otherwise the legacy API.
    """
    if p_export is not None:
        # New API call
        if pv is None or demand is None or p_import is None:
            raise ValueError(
                "New API requires pv, demand, p_import, and p_export keyword arguments."
            )
        return _compute_kpis_new(
            pv=pv,
            p_export=p_export,
            demand=demand,
            p_import=p_import,
            bat_cap=bat_cap if bat_cap is not None else 0.0,
            b_charge=b_charge,
            prices_import=prices_import,
            prices_export=prices_export,
        )

    # Legacy API call
    if demand is None or pv is None or results is None:
        raise ValueError(
            "Legacy API requires demand, pv, and results positional arguments."
        )
    return _compute_kpis_legacy(
        demand,
        pv,
        results,
        bat_cap_kwh=bat_cap_kwh if bat_cap_kwh is not None else 0.0,
        energy_price=energy_price,
    )
