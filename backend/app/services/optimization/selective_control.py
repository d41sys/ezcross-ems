"""Selective Control meta-controller.

Phase C.8 — Recommends an optimization algorithm based on forecast quality
and market conditions.

Decision logic (evaluated in priority order):
  1. High PV forecast uncertainty (p90/p50 ratio > 1.3) → rule_based
  2. Price spike in import tariff (max > 0.25 EUR/kWh) → mpc
  3. Default → milp
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence

_HIGH_UNCERTAINTY_THRESHOLD = 1.3  # p90/p50 ratio above which we flag uncertainty
_PRICE_SPIKE_THRESHOLD = 0.25  # EUR/kWh; above this we use rolling-horizon MPC

_REASON_UNCERTAINTY = (
    "High PV forecast uncertainty detected (p90/p50 ratio > {ratio:.2f}). "
    "Rule-based dispatch is more robust under uncertain generation."
)
_REASON_PRICE_SPIKE = (
    "Price spike detected (max import price {price:.3f} EUR/kWh > "
    f"{_PRICE_SPIKE_THRESHOLD} EUR/kWh). MPC provides rolling-horizon "
    "re-optimisation to react to intra-day price movements."
)
_REASON_DEFAULT = (
    "Conditions are stable: low forecast uncertainty and no price spike. "
    "MILP delivers the globally optimal schedule over the full horizon."
)


def _validate_finite_series(values: Sequence[float], name: str) -> list[float]:
    """Validate that values is a sequence of finite, non-boolean real numbers."""
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")

    validated: list[float] = []
    for idx, val in enumerate(values):
        if isinstance(val, bool) or not isinstance(val, numbers.Real):
            raise ValueError(
                f"{name}[{idx}] must be a finite number, got {type(val).__name__}"
            )
        fval = float(val)
        if not math.isfinite(fval):
            raise ValueError(f"{name}[{idx}] must be finite, got {val!r}")
        validated.append(fval)
    return validated


def _pv_uncertainty_ratio(
    pv_p50: list[float],
    pv_p90: list[float],
) -> float:
    """Return the maximum p90/p50 ratio across all non-zero p50 hours."""
    max_ratio = 1.0
    for p50, p90 in zip(pv_p50, pv_p90, strict=True):
        if p50 > 0.0:
            ratio = p90 / p50
            if ratio > max_ratio:
                max_ratio = ratio
    return max_ratio


def recommend_algorithm(
    pv_p50: Sequence[float],
    pv_p90: Sequence[float],
    import_prices: Sequence[float],
) -> dict[str, str]:
    """Recommend an optimization algorithm for the given conditions.

    Args:
        pv_p50: Hourly PV generation P50 forecast (kWh).
        pv_p90: Hourly PV generation P90 forecast (kWh).
        import_prices: Hourly electricity import prices (EUR/kWh).

    Returns:
        Dict with keys:
          - "algorithm": one of "rule_based", "milp", "mpc"
          - "reason": human-readable explanation of the recommendation

    Raises:
        ValueError: If any series contains NaN, Inf, bool, or non-numeric entries,
            or if pv_p50 and pv_p90 have mismatched lengths.
    """
    validated_p50 = _validate_finite_series(pv_p50, "pv_p50")
    validated_p90 = _validate_finite_series(pv_p90, "pv_p90")
    validated_prices = _validate_finite_series(import_prices, "import_prices")

    if len(validated_p50) != len(validated_p90):
        raise ValueError(
            "pv_p50 and pv_p90 must have the same length "
            f"(got {len(validated_p50)} and {len(validated_p90)})"
        )

    # Check PV forecast uncertainty
    ratio = _pv_uncertainty_ratio(validated_p50, validated_p90)
    if ratio > _HIGH_UNCERTAINTY_THRESHOLD:
        return {
            "algorithm": "rule_based",
            "reason": _REASON_UNCERTAINTY.format(ratio=ratio),
        }

    # Check for price spike
    max_price = max(validated_prices) if validated_prices else 0.0
    if max_price > _PRICE_SPIKE_THRESHOLD:
        return {
            "algorithm": "mpc",
            "reason": _REASON_PRICE_SPIKE.format(price=max_price),
        }

    # Default: globally optimal LP
    return {
        "algorithm": "milp",
        "reason": _REASON_DEFAULT,
    }
