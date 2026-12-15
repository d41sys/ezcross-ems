"""Pure unit tests for P5 baseline-delta KPI comparison and schedule imbalance."""

from __future__ import annotations

import math

import pytest

from app.services.calculations.baseline_delta import (
    compute_baseline_delta_kpis,
    compute_schedule_imbalance,
)


class TestComputeScheduleImbalance:
    def test_exact_dual_price_settlement_and_volumes(self) -> None:
        # Step 0: dev = +2 kW (short, 2 kWh @ 120 EUR/MWh => +0.24 EUR cost)
        # Step 1: dev = -2 kW (long, 2 kWh @ 40 EUR/MWh => 0.08 EUR revenue)
        # Step 2: dev =  0 kW (exact match)
        # Step 3: dev = +4 kW (short, 4 kWh @ 120 EUR/MWh => +0.48 EUR cost)
        result = compute_schedule_imbalance(
            {
                "committed_schedule_kw": [10.0, 10.0, 10.0, 10.0],
                "actual_net_grid_kw": [12.0, 8.0, 10.0, 14.0],
                "imbalance_short_price_eur_mwh": 120.0,
                "imbalance_long_price_eur_mwh": 40.0,
                "timestep_minutes": 60.0,
            }
        )

        assert result["horizon_steps"] == 4
        assert result["deviation_kw"] == [2.0, -2.0, 0.0, 4.0]
        assert math.isclose(result["positive_imbalance_kwh"], 6.0, abs_tol=1e-6)
        assert math.isclose(result["negative_imbalance_kwh"], 2.0, abs_tol=1e-6)
        assert math.isclose(result["total_imbalance_volume_kwh"], 8.0, abs_tol=1e-6)
        assert math.isclose(result["net_imbalance_kwh"], 4.0, abs_tol=1e-6)
        assert math.isclose(result["imbalance_cost_eur"], 0.72, abs_tol=1e-6)
        assert math.isclose(result["imbalance_revenue_eur"], 0.08, abs_tol=1e-6)
        assert math.isclose(result["net_imbalance_settlement_eur"], 0.64, abs_tol=1e-6)
        assert math.isclose(result["brp_settlement_cost_eur"], 0.64, abs_tol=1e-6)
        # Committed volume = 40 kWh, total imbalance = 8 kWh => adherence = 80.0%
        assert math.isclose(result["schedule_adherence_pct"], 80.0, abs_tol=1e-4)
        assert math.isclose(result["max_abs_deviation_kw"], 4.0, abs_tol=1e-6)
        assert len(result["intervals"]) == 4
        assert result["intervals"][1]["settlement_eur"] == -0.08

    def test_15_minute_mtu_scales_energy_and_cost(self) -> None:
        result = compute_schedule_imbalance(
            {
                "committed_schedule_kw": [20.0, 20.0, 20.0, 20.0],
                "actual_net_grid_kw": [24.0, 24.0, 16.0, 16.0],
                "imbalance_short_price_eur_mwh": 100.0,
                "imbalance_long_price_eur_mwh": 50.0,
                "timestep_minutes": 15.0,
            }
        )
        # dt = 0.25h: +4 kW * 2 steps = +2.0 kWh short, -4 kW * 2 steps = 2.0 kWh long
        assert math.isclose(result["dt_hours"], 0.25, abs_tol=1e-6)
        assert math.isclose(result["positive_imbalance_kwh"], 2.0, abs_tol=1e-6)
        assert math.isclose(result["negative_imbalance_kwh"], 2.0, abs_tol=1e-6)
        assert math.isclose(result["imbalance_cost_eur"], 0.20, abs_tol=1e-6)
        assert math.isclose(result["imbalance_revenue_eur"], 0.10, abs_tol=1e-6)
        assert math.isclose(result["net_imbalance_settlement_eur"], 0.10, abs_tol=1e-6)

    def test_zero_deviation_has_100_pct_adherence_and_zero_cost(self) -> None:
        schedule = [5.0, 8.0, -3.0, 0.0]
        result = compute_schedule_imbalance(
            {
                "committed_schedule_kw": schedule,
                "actual_net_grid_kw": list(schedule),
                "imbalance_short_price_eur_mwh": 150.0,
                "imbalance_long_price_eur_mwh": 30.0,
            }
        )
        assert result["positive_imbalance_kwh"] == 0.0
        assert result["negative_imbalance_kwh"] == 0.0
        assert result["total_imbalance_volume_kwh"] == 0.0
        assert result["imbalance_cost_eur"] == 0.0
        assert result["imbalance_revenue_eur"] == 0.0
        assert result["net_imbalance_settlement_eur"] == 0.0
        assert result["max_abs_deviation_kw"] == 0.0
        assert result["schedule_adherence_pct"] == 100.0

    def test_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            compute_schedule_imbalance(
                {"committed_schedule_kw": [], "actual_net_grid_kw": []}
            )
        with pytest.raises(ValueError, match="length"):
            compute_schedule_imbalance(
                {"committed_schedule_kw": [1.0, 2.0], "actual_net_grid_kw": [1.0]}
            )
        with pytest.raises(ValueError, match="finite"):
            compute_schedule_imbalance(
                {
                    "committed_schedule_kw": [1.0, float("nan")],
                    "actual_net_grid_kw": [1.0, 2.0],
                }
            )
        with pytest.raises(ValueError, match="finite real number"):
            compute_schedule_imbalance(
                {
                    "committed_schedule_kw": [True, 2.0],
                    "actual_net_grid_kw": [1.0, 2.0],
                }
            )
        with pytest.raises(ValueError, match="timestep_minutes"):
            compute_schedule_imbalance(
                {
                    "committed_schedule_kw": [1.0],
                    "actual_net_grid_kw": [1.0],
                    "timestep_minutes": 0.0,
                }
            )


class TestComputeBaselineDeltaKpis:
    def test_computes_exact_deltas_and_summary_from_runner_keys(self) -> None:
        baseline_kpis = {
            "total_cost_eur": 100.0,
            "peak_import_kw": 20.0,
            "grid_import_kwh": 400.0,
            "grid_export_kwh": 50.0,
            "self_sufficiency_pct": 40.0,
            "self_consumption_pct": 60.0,
            "co2_emissions_kg": 150.0,
        }
        candidate_kpis = {
            "total_cost_eur": 80.0,
            "peak_import_kw": 15.0,
            "grid_import_kwh": 320.0,
            "grid_export_kwh": 70.0,
            "self_sufficiency_pct": 52.0,
            "self_consumption_pct": 72.5,
            "co2_emissions_kg": 120.0,
        }

        result = compute_baseline_delta_kpis(
            {
                "baseline_kpis": baseline_kpis,
                "candidate_kpis": candidate_kpis,
                "committed_schedule_kw": [10.0, 10.0],
                "actual_net_grid_kw": [9.0, 11.0],
                "imbalance_short_price_eur_mwh": 120.0,
                "imbalance_long_price_eur_mwh": 40.0,
            }
        )

        metrics = result["metrics"]
        assert metrics["total_cost_eur"]["delta_abs"] == -20.0
        assert metrics["total_cost_eur"]["delta_pct"] == -20.0
        assert metrics["peak_import_kw"]["delta_abs"] == -5.0
        assert metrics["peak_import_kw"]["delta_pct"] == -25.0
        assert metrics["total_import_kwh"]["delta_abs"] == -80.0
        assert metrics["total_export_kwh"]["delta_abs"] == 20.0
        assert metrics["self_sufficiency_pct"]["delta_abs"] == 12.0
        assert metrics["self_consumption_pct"]["delta_abs"] == 12.5
        assert metrics["co2_kg"]["delta_abs"] == -30.0
        assert metrics["co2_kg"]["delta_pct"] == -20.0

        summary = result["summary"]
        assert summary["cost_savings_eur"] == 20.0
        assert summary["cost_savings_pct"] == 20.0
        assert summary["peak_reduction_kw"] == 5.0
        assert summary["peak_reduction_pct"] == 25.0
        assert summary["co2_reduction_kg"] == 30.0
        assert summary["self_sufficiency_delta_pp"] == 12.0
        assert summary["self_consumption_delta_pp"] == 12.5

        imbalance = result["imbalance"]
        assert imbalance is not None
        assert math.isclose(imbalance["total_imbalance_volume_kwh"], 2.0, abs_tol=1e-6)
        assert math.isclose(
            imbalance["net_imbalance_settlement_eur"], 0.08, abs_tol=1e-6
        )

    def test_zero_baseline_metric_handled_without_division_error(self) -> None:
        result = compute_baseline_delta_kpis(
            {
                "baseline_kpis": {"total_cost_eur": 0.0, "total_export_kwh": 0.0},
                "candidate_kpis": {"total_cost_eur": 0.0, "total_export_kwh": 12.0},
            }
        )
        assert result["metrics"]["total_cost_eur"]["delta_pct"] == 0.0
        assert result["metrics"]["total_export_kwh"]["delta_pct"] is None
        assert result["imbalance"] is None

    def test_invalid_kpi_mapping_raises(self) -> None:
        with pytest.raises(ValueError, match="baseline_kpis"):
            compute_baseline_delta_kpis({"baseline_kpis": "bad", "candidate_kpis": {}})
        with pytest.raises(ValueError, match="finite"):
            compute_baseline_delta_kpis(
                {
                    "baseline_kpis": {"total_cost_eur": float("inf")},
                    "candidate_kpis": {"total_cost_eur": 10.0},
                }
            )
