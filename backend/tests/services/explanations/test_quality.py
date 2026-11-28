"""Tests for explanation quality metrics."""

from app.services.explanations.quality import (
    QualityMetric,
    QualityReport,
    compute_quality,
)


class TestQualityMetrics:
    def test_forecasting_quality(self) -> None:
        blocks = [
            {
                "kind": "residuals",
                "inline_payload": {"summary": {"mae": 1.25, "rmse": 2.5}},
            },
            {
                "kind": "uncertainty",
                "inline_payload": {"summary": {"coverage_p10_p90": 0.82}},
            },
        ]
        report = compute_quality(blocks, "forecasting")
        names = {m.name for m in report.metrics}
        assert "mae" in names
        assert "rmse" in names
        assert "coverage_p10_p90" in names

        summary = report.summary()
        assert summary["mae"]["value"] == 1.25
        assert summary["mae"]["direction"] == "lower_is_better"
        assert summary["rmse"]["value"] == 2.5
        assert summary["coverage_p10_p90"]["value"] == 0.82
        assert summary["coverage_p10_p90"]["direction"] == "higher_is_better"

    def test_optimisation_reconstruction_is_measured_drift(self) -> None:
        blocks = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {"components": {"a": 10.0, "b": 2.5}, "total": 12.0},
            }
        ]
        summary = compute_quality(blocks, "optimisation").summary()
        assert summary["objective_reconstruction"]["value"] == 0.5
        assert summary["objective_reconstruction"]["direction"] == "lower_is_better"

    def test_optimisation_without_terms_has_no_reconstruction_metric(self) -> None:
        blocks = [
            {
                "kind": "objective_decomposition",
                "inline_payload": {"components": {}, "total": 0.0},
            }
        ]
        assert compute_quality(blocks, "optimisation").metrics == []

    def test_empty_blocks(self) -> None:
        report = compute_quality([], "forecasting")
        assert len(report.metrics) == 0

    def test_summary_format(self) -> None:
        report = QualityReport(
            metrics=[
                QualityMetric(name="mae", direction="lower_is_better", value=1.0),
            ]
        )
        summary = report.summary()
        assert summary["mae"]["value"] == 1.0
        assert summary["mae"]["direction"] == "lower_is_better"
