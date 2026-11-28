"""Explanation quality metrics computed from real evidence blocks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
        return {
            m.name: {"value": m.value, "direction": m.direction} for m in self.metrics
        }


def compute_quality(blocks: list[dict[str, Any]], workload: str) -> QualityReport:
    """Compute quality metrics from real explanation block summaries."""
    metrics: list[QualityMetric] = []

    res_block = next((b for b in blocks if b.get("kind") == "residuals"), None)
    unc_block = next((b for b in blocks if b.get("kind") == "uncertainty"), None)

    if res_block is not None:
        summary = (res_block.get("inline_payload") or {}).get("summary") or {}
        quality = res_block.get("quality") or {}
        mae = (
            summary.get("mae") if summary.get("mae") is not None else quality.get("mae")
        )
        rmse = (
            summary.get("rmse")
            if summary.get("rmse") is not None
            else quality.get("rmse")
        )
        sample_count = quality.get("sample_count")

        if mae is not None:
            metrics.append(
                QualityMetric(
                    name="mae",
                    direction="lower_is_better",
                    value=round(float(mae), 4),
                    sample_count=sample_count,
                    limitation="Mean absolute error over validation window (kW)",
                )
            )
        if rmse is not None:
            metrics.append(
                QualityMetric(
                    name="rmse",
                    direction="lower_is_better",
                    value=round(float(rmse), 4),
                    sample_count=sample_count,
                    limitation="Root mean squared error over validation window (kW)",
                )
            )

    if unc_block is not None:
        summary = (unc_block.get("inline_payload") or {}).get("summary") or {}
        quality = unc_block.get("quality") or {}
        cov = (
            summary.get("coverage_p10_p90")
            if summary.get("coverage_p10_p90") is not None
            else quality.get("coverage_p10_p90")
        )
        sample_count = quality.get("sample_count")

        if cov is not None:
            metrics.append(
                QualityMetric(
                    name="coverage_p10_p90",
                    direction="higher_is_better",
                    value=round(float(cov), 4),
                    threshold=0.8,
                    sample_count=sample_count,
                    limitation="Empirical coverage of P10-P90 prediction intervals",
                )
            )

    if workload == "optimisation":
        # Real reconstruction error: |per-term sum − solver objective|. Only emitted when
        # the decomposition has terms; an empty breakdown has nothing to reconcile.
        opt_block = next(
            (b for b in blocks if b.get("kind") == "objective_decomposition"), None
        )
        payload = (opt_block or {}).get("inline_payload") or {}
        components = payload.get("components") or {}
        if components:
            recomputed = payload.get("recomputed_total")
            if recomputed is None:
                recomputed = sum(float(v) for v in components.values())
            total = float(payload.get("total") or 0.0)
            metrics.append(
                QualityMetric(
                    name="objective_reconstruction",
                    direction="lower_is_better",
                    value=round(abs(float(recomputed) - total), 6),
                    threshold=max(0.01, abs(total) * 0.001),
                )
            )

    return QualityReport(metrics=metrics)
