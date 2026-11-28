"""Tests for optimization schemas (Phase C.2)."""

import pytest
from pydantic import ValidationError

from app.services.optimization.schemas import (
    AssetSpec,
    HourlyDispatch,
    KPIs,
    ProblemInputs,
    Solution,
    TariffSchedule,
)


class TestAssetSpec:
    def test_battery_with_all_fields(self) -> None:
        spec = AssetSpec(
            asset_id=1,
            asset_type="BATTERY",
            capacity_kw=50.0,
            capacity_kwh=100.0,
            soc_min=0.1,
            soc_max=0.9,
            charge_efficiency=0.95,
            discharge_efficiency=0.92,
        )
        assert spec.capacity_kwh == 100.0
        assert spec.soc_min == 0.1

    def test_solar_pv_minimal(self) -> None:
        spec = AssetSpec(asset_id=2, asset_type="SOLAR_PV", capacity_kw=100.0)
        assert spec.capacity_kwh is None
        assert spec.charge_efficiency == 0.95  # default

    def test_invalid_capacity_zero(self) -> None:
        with pytest.raises(ValidationError):
            AssetSpec(asset_id=1, asset_type="BATTERY", capacity_kw=0.0)

    def test_soc_min_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            AssetSpec(asset_id=1, asset_type="BATTERY", capacity_kw=10.0, soc_min=-0.1)

    def test_frozen_immutable(self) -> None:
        spec = AssetSpec(asset_id=1, asset_type="BATTERY", capacity_kw=10.0)
        with pytest.raises(Exception):  # ValidationError or AttributeError
            spec.capacity_kw = 20.0  # type: ignore[misc]


class TestTariffSchedule:
    def test_basic_creation(self) -> None:
        t = TariffSchedule(
            import_prices=[0.12] * 24,
            export_prices=[0.07] * 24,
        )
        assert len(t.import_prices) == 24

    def test_frozen_immutable(self) -> None:
        t = TariffSchedule(import_prices=[0.1], export_prices=[0.05])
        with pytest.raises(Exception):
            t.import_prices = [0.2]  # type: ignore[misc]


class TestProblemInputs:
    def test_valid_problem(self) -> None:
        inputs = ProblemInputs(
            environment_id=1,
            horizon_hours=24,
            pv_forecast_p50=[1.0] * 24,
            demand_forecast=[2.0] * 24,
            assets=[AssetSpec(asset_id=1, asset_type="SOLAR_PV", capacity_kw=10.0)],
            tariffs=TariffSchedule(
                import_prices=[0.15] * 24, export_prices=[0.08] * 24
            ),
        )
        assert inputs.grid_limit_kw == 100.0

    def test_horizon_too_large(self) -> None:
        with pytest.raises(ValidationError):
            ProblemInputs(
                environment_id=1,
                horizon_hours=9000,
                pv_forecast_p50=[],
                demand_forecast=[],
                assets=[],
                tariffs=TariffSchedule(import_prices=[], export_prices=[]),
            )


class TestHourlyDispatch:
    def test_valid(self) -> None:
        d = HourlyDispatch(
            hour=0,
            pv_kw=5.0,
            battery_charge_kw=2.0,
            battery_discharge_kw=0.0,
            grid_import_kw=0.0,
            grid_export_kw=3.0,
            battery_soc=50.0,
        )
        assert d.hour == 0

    def test_negative_pv_fails(self) -> None:
        with pytest.raises(ValidationError):
            HourlyDispatch(
                hour=0,
                pv_kw=-1.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=0.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            )


class TestKPIs:
    def test_valid_kpis(self) -> None:
        k = KPIs(
            total_cost_eur=5.5,
            grid_import_kwh=10.0,
            grid_export_kwh=2.0,
            self_consumption_pct=80.0,
            self_sufficiency_pct=70.0,
            peak_import_kw=15.0,
        )
        assert k.total_cost_eur == pytest.approx(5.5)

    def test_self_consumption_out_of_range(self) -> None:
        with pytest.raises(ValidationError):
            KPIs(
                total_cost_eur=0.0,
                grid_import_kwh=0.0,
                grid_export_kwh=0.0,
                self_consumption_pct=150.0,
                self_sufficiency_pct=50.0,
                peak_import_kw=0.0,
            )


class TestSolution:
    def test_build_solution(self) -> None:
        dispatch = [
            HourlyDispatch(
                hour=h,
                pv_kw=0.0,
                battery_charge_kw=0.0,
                battery_discharge_kw=0.0,
                grid_import_kw=1.0,
                grid_export_kw=0.0,
                battery_soc=0.0,
            )
            for h in range(3)
        ]
        kpis = KPIs(
            total_cost_eur=0.3,
            grid_import_kwh=3.0,
            grid_export_kwh=0.0,
            self_consumption_pct=100.0,
            self_sufficiency_pct=0.0,
            peak_import_kw=1.0,
        )
        sol = Solution(
            algorithm="milp",
            status="optimal",
            dispatch=dispatch,
            kpis=kpis,
            solve_time_s=0.01,
        )
        assert sol.algorithm == "milp"
        assert len(sol.dispatch) == 3
