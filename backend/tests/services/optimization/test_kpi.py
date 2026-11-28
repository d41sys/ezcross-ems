"""Unit tests for optimization KPI computation.

Pure function tests — no DB, no fixtures, no mocking.
"""

import pytest

from app.services.optimization.kpi import compute_kpis
from app.services.optimization.schemas import HourlyDispatch, TariffSchedule


class TestComputeKpis:
    """Test KPI computation from dispatch schedules."""

    def test_basic_cost_calculation(self) -> None:
        """Verify cost = (import_kwh * import_price) - (export_kwh * export_price)."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=5.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=10.0,
                grid_export_kw=2.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=3.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=8.0,
                grid_export_kw=1.0,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.30],
            export_prices=[0.10, 0.08],
        )
        pv_forecast = [5.0, 3.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Cost = (10*0.25 - 2*0.10) + (8*0.30 - 1*0.08) = (2.5 - 0.2) + (2.4 - 0.08) = 4.62
        assert kpis.total_cost_eur == pytest.approx(4.62, abs=0.01)
        assert kpis.grid_import_kwh == 18.0
        assert kpis.grid_export_kwh == 3.0

    def test_self_consumption_with_pv(self) -> None:
        """Self-consumption = (PV used directly / total PV) * 100."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=10.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=3.0,  # 3 kW exported, 7 kW used directly
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=8.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=2.0,  # 2 kW exported, 6 kW used directly
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.25],
            export_prices=[0.10, 0.10],
        )
        pv_forecast = [10.0, 8.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Total PV = 18.0 kWh
        # PV used directly = (10-3) + (8-2) = 13.0 kWh
        # Self-consumption = 13.0 / 18.0 * 100 = 72.22%
        assert kpis.self_consumption_pct == pytest.approx(72.22, abs=0.01)

    def test_self_consumption_zero_pv(self) -> None:
        """Zero PV should return 100% self-consumption (edge case)."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=10.0,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25],
            export_prices=[0.10],
        )
        pv_forecast = [0.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Zero PV → 100% self-consumption by definition
        assert kpis.self_consumption_pct == 100.0

    def test_self_sufficiency_full_pv_coverage(self) -> None:
        """Self-sufficiency = (demand met without import / total demand) * 100."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=15.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=5.0,  # Surplus exported
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=12.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=2.0,  # Surplus exported
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.25],
            export_prices=[0.10, 0.10],
        )
        pv_forecast = [15.0, 12.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Total PV = 27.0 kWh
        # Grid import = 0.0 kWh
        # Self-sufficiency = 27.0 / 27.0 * 100 = 100%
        assert kpis.self_sufficiency_pct == 100.0

    def test_self_sufficiency_partial_import(self) -> None:
        """Self-sufficiency with some grid import."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=5.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=5.0,  # Need grid import
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=8.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=2.0,  # Need grid import
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.25],
            export_prices=[0.10, 0.10],
        )
        pv_forecast = [5.0, 8.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Total demand served = grid_import + PV = 7.0 + 13.0 = 20.0 kWh
        # PV contribution = 13.0 kWh
        # Self-sufficiency = 13.0 / 20.0 * 100 = 65%
        assert kpis.self_sufficiency_pct == 65.0

    def test_self_sufficiency_zero_demand(self) -> None:
        """Zero demand should return 100% self-sufficiency (edge case)."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=10.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=10.0,  # All exported
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25],
            export_prices=[0.10],
        )
        pv_forecast = [10.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # demand_served = 0 + 10 = 10
        # self_sufficiency = (10 - 0) / 10 * 100 = 100%
        assert kpis.self_sufficiency_pct == 100.0

    def test_peak_import_tracking(self) -> None:
        """Peak import should track max grid_import_kw."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=5.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=8.5,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=3.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=12.3,  # Peak
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=2,
                pv_kw=7.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=6.0,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.30, 0.25],
            export_prices=[0.10, 0.10, 0.10],
        )
        pv_forecast = [5.0, 3.0, 7.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        assert kpis.peak_import_kw == 12.3

    def test_tariff_shorter_than_dispatch(self) -> None:
        """Graceful handling when tariff list is shorter than dispatch."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=5.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=10.0,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=1,
                pv_kw=3.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=8.0,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
            HourlyDispatch(
                hour=2,
                pv_kw=7.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=12.0,
                grid_export_kw=0.0,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25, 0.30],  # Only 2 hours, dispatch has 3
            export_prices=[0.10, 0.10],
        )
        pv_forecast = [5.0, 3.0, 7.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Hour 2 should use default price of 0.0
        # Cost = (10*0.25) + (8*0.30) + (12*0.0) = 2.5 + 2.4 + 0 = 4.9
        assert kpis.total_cost_eur == pytest.approx(4.9, abs=0.01)
        assert kpis.grid_import_kwh == 30.0

    def test_percentage_clamping(self) -> None:
        """Percentages should be clamped to [0, 100]."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=10.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=0.0,  # All PV used directly
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.25],
            export_prices=[0.10],
        )
        pv_forecast = [10.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Self-consumption = 100% (all PV used)
        # Self-sufficiency = 100% (no import)
        assert 0.0 <= kpis.self_consumption_pct <= 100.0
        assert 0.0 <= kpis.self_sufficiency_pct <= 100.0
        assert kpis.self_consumption_pct == 100.0
        assert kpis.self_sufficiency_pct == 100.0

    def test_negative_cost_with_export_revenue(self) -> None:
        """Net negative cost when export revenue exceeds import cost."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=20.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=2.0,
                grid_export_kw=15.0,  # Large export
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.10],
            export_prices=[0.20],  # High export price
        )
        pv_forecast = [20.0]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # Cost = (2*0.10) - (15*0.20) = 0.2 - 3.0 = -2.8 (net revenue)
        assert kpis.total_cost_eur == pytest.approx(-2.8, abs=0.01)

    def test_rounding_precision(self) -> None:
        """Verify KPIs are rounded to correct decimal places."""
        dispatch = [
            HourlyDispatch(
                hour=0,
                pv_kw=5.123456,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=10.987654,
                grid_export_kw=2.345678,
                battery_soc=0.5,
            ),
        ]
        tariffs = TariffSchedule(
            import_prices=[0.251234],
            export_prices=[0.098765],
        )
        pv_forecast = [5.123456]

        kpis = compute_kpis(dispatch, tariffs, pv_forecast)

        # total_cost_eur: 4 decimals
        assert isinstance(kpis.total_cost_eur, float)
        assert len(str(kpis.total_cost_eur).split(".")[-1]) <= 4

        # grid_import_kwh: 4 decimals
        assert kpis.grid_import_kwh == pytest.approx(10.9877, abs=0.0001)

        # percentages: 2 decimals
        assert len(str(kpis.self_consumption_pct).split(".")[-1]) <= 2
        assert len(str(kpis.self_sufficiency_pct).split(".")[-1]) <= 2
