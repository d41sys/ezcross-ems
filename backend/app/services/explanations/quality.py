"""Explanation quality metrics computed from real evidence blocks."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any


def _normalize_zero(value: float) -> float:
    """Normalize IEEE-754 negative zero to positive 0.0."""
    return 0.0 if value == 0.0 else value


def _round_clean(value: float, ndigits: int) -> float:
    """Round a finite float and normalize -0.0 to 0.0."""
    return _normalize_zero(round(value, ndigits))


def _as_dict(value: Any) -> dict[str, Any]:
    """Return value if it is a dict, otherwise an empty dict."""
    return value if isinstance(value, dict) else {}


def _coerce_finite_float(value: Any) -> float | None:
    """Convert numeric input to a finite float, rejecting bools and non-finite values."""
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return _normalize_zero(parsed)


def _coerce_sample_count(value: Any) -> int | None:
    """Accept non-bool non-negative integer sample counts; ignore malformed values."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _extract_metric(
    summary: dict[str, Any], quality: dict[str, Any], key: str
) -> float | None:
    """Extract a finite metric value from summary, falling back to quality."""
    val = _coerce_finite_float(summary.get(key))
    if val is not None:
        return val
    return _coerce_finite_float(quality.get(key))


@dataclass(frozen=True)
class QualityMetric:
    name: str
    direction: str  # "higher_is_better" or "lower_is_better"
    value: float
    threshold: float | None = None
    sample_count: int | None = None
    limitation: str | None = None


@dataclass(frozen=True)
class QualityReport:
    metrics: list[QualityMetric] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for m in self.metrics:
            val = _coerce_finite_float(m.value)
            if val is None:
                continue
            result[m.name] = {"value": val, "direction": m.direction}
        return result


def compute_quality(blocks: list[dict[str, Any]], workload: str) -> QualityReport:
    """Compute quality metrics from real explanation block summaries."""
    metrics: list[QualityMetric] = []

    if isinstance(blocks, Iterable) and not isinstance(blocks, (str, bytes)):
        valid_blocks = [b for b in blocks if isinstance(b, dict)]
    else:
        valid_blocks = []

    res_block = next((b for b in valid_blocks if b.get("kind") == "residuals"), None)
    unc_block = next((b for b in valid_blocks if b.get("kind") == "uncertainty"), None)

    if res_block is not None:
        summary = _as_dict(_as_dict(res_block.get("inline_payload")).get("summary"))
        quality = _as_dict(res_block.get("quality"))
        mae = _extract_metric(summary, quality, "mae")
        rmse = _extract_metric(summary, quality, "rmse")
        sample_count = _coerce_sample_count(quality.get("sample_count"))

        if mae is not None:
            metrics.append(
                QualityMetric(
                    name="mae",
                    direction="lower_is_better",
                    value=_round_clean(mae, 4),
                    sample_count=sample_count,
                    limitation="Mean absolute error over validation window (kW)",
                )
            )
        if rmse is not None:
            metrics.append(
                QualityMetric(
                    name="rmse",
                    direction="lower_is_better",
                    value=_round_clean(rmse, 4),
                    sample_count=sample_count,
                    limitation="Root mean squared error over validation window (kW)",
                )
            )

    if unc_block is not None:
        summary = _as_dict(_as_dict(unc_block.get("inline_payload")).get("summary"))
        quality = _as_dict(unc_block.get("quality"))
        cov = _extract_metric(summary, quality, "coverage_p10_p90")
        sample_count = _coerce_sample_count(quality.get("sample_count"))

        if cov is not None:
            metrics.append(
                QualityMetric(
                    name="coverage_p10_p90",
                    direction="higher_is_better",
                    value=_round_clean(cov, 4),
                    threshold=0.8,
                    sample_count=sample_count,
                    limitation="Empirical coverage of P10-P90 prediction intervals",
                )
            )

    if workload == "optimisation":
        # Real reconstruction error: |per-term sum − solver objective|. Only emitted when
        # the decomposition has terms; an empty breakdown has nothing to reconcile.
        opt_block = next(
            (b for b in valid_blocks if b.get("kind") == "objective_decomposition"),
            None,
        )
        payload = _as_dict(_as_dict(opt_block).get("inline_payload"))
        components = _as_dict(payload.get("components"))
        if components:
            valid_values = [
                v
                for raw in components.values()
                if (v := _coerce_finite_float(raw)) is not None
            ]
            recomputed = _coerce_finite_float(payload.get("recomputed_total"))
            if recomputed is None and valid_values:
                try:
                    recomputed_sum = math.fsum(valid_values)
                except OverflowError:
                    recomputed = None
                else:
                    recomputed = (
                        _normalize_zero(recomputed_sum)
                        if math.isfinite(recomputed_sum)
                        else None
                    )
            raw_total = payload.get("total")
            total = 0.0 if raw_total is None else _coerce_finite_float(raw_total)
            if recomputed is not None and total is not None:
                diff = abs(recomputed - total)
                threshold = max(0.01, abs(total) * 0.001)
                if math.isfinite(diff) and math.isfinite(threshold):
                    metrics.append(
                        QualityMetric(
                            name="objective_reconstruction",
                            direction="lower_is_better",
                            value=_round_clean(diff, 6),
                            threshold=_normalize_zero(threshold),
                        )
                    )

    return QualityReport(metrics=metrics)
