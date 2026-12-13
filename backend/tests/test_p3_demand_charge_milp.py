"""Pure unit tests for MILP demand-charge peak shaving, CSV price-strip parsing, and ToU expansion."""

from __future__ import annotations

import math

import pytest

from app.models.tariff_profile import TariffProfile
from app.services.optimization.algorithms.milp import solve_milp
from app.services.optimization.schemas import AssetSpec, ProblemInputs, TariffSchedule
from app.services.tariff_service import (
    TariffServiceError,
    evaluate_tariff_profile_pure,
    expand_tou_price_series,
    parse_price_strip_csv,
)


def _battery(cap_kw: float = 10.0, cap_kwh: float = 20.0) -> AssetSpec:
    return AssetSpec(
        asset_id=101,
        asset_type="BATTERY",
        capacity_kw=cap_kw,
        capacity_kwh=cap_kwh,
        soc_min=0.1,
        soc_max=0.9,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
    )


class TestMILPDemandChargePeakShaving:
    """Verify peak-import auxiliary LP variable shaves peak demand cleanly."""

    def test_demand_charge_shaves_peak_vs_zero_demand_charge(self) -> None:
        # Flat energy tariff: without demand charge, battery has no incentive
        # to shave the evening 20 kW spike. With demand charge > 0, MILP pre-charges
        # during off-peak hours and discharges during the spike to lower peak import!
        demand = [2.0] * 17 + [20.0, 18.0] + [2.0] * 5
        pv = [0.0] * 24
        flat_import = [0.20] * 24
        flat_export = [0.07] * 24
        bat = _battery(cap_kw=12.0, cap_kwh=30.0)

        inputs_no_dc = ProblemInputs(
            environment_id=1,
            horizon_hours=24,
            pv_forecast_p50=pv,
            demand_forecast=demand,
            assets=[bat],
            tariffs=TariffSchedule(
                import_prices=flat_import,
                export_prices=flat_export,
                demand_charge_eur_per_kw=0.0,
            ),
            grid_limit_kw=100.0,
        )
        inputs_with_dc = ProblemInputs(
            environment_id=1,
            horizon_hours=24,
            pv_forecast_p50=pv,
            demand_forecast=demand,
            assets=[bat],
            tariffs=TariffSchedule(
                import_prices=flat_import,
                export_prices=flat_export,
                demand_charge_eur_per_kw=15.0,
            ),
            grid_limit_kw=100.0,
        )

        sol_no_dc = solve_milp(inputs_no_dc, initial_soc=3.0)
        sol_with_dc = solve_milp(inputs_with_dc, initial_soc=3.0)

        assert sol_no_dc.status == "optimal"
        assert sol_with_dc.status == "optimal"

        # Peak import must drop significantly when demand charge is active
        assert sol_with_dc.kpis.peak_import_kw < sol_no_dc.kpis.peak_import_kw - 5.0
        assert sol_with_dc.kpis.peak_import_kw < 12.0

        # Evaluate both dispatches under the 15 EUR/kW billed tariff:
        # demand-charge-aware dispatch must achieve strictly lower total billed cost!
        no_dc_billed_under_dc = (
            sol_no_dc.kpis.total_cost_eur + sol_no_dc.kpis.peak_import_kw * 15.0
        )
        assert sol_with_dc.kpis.total_cost_eur < no_dc_billed_under_dc - 50.0

        # Metadata reflects auxiliary variable only when demand charge > 0
        assert sol_no_dc.metadata["n_variables"] == 5 * 24
        assert "demand_charge_eur_per_kw" not in sol_no_dc.metadata
        assert sol_with_dc.metadata["n_variables"] == 5 * 24 + 1
        assert sol_with_dc.metadata["demand_charge_eur_per_kw"] == 15.0

    def test_demand_charge_with_complementarity_binaries_and_15min_mtu(self) -> None:
        # 4 hours at 15-min MTU = 16 steps; includes negative import price triggering binaries
        n_steps = 16
        demand_kwh = [0.5] * 10 + [4.0, 4.0] + [0.5] * 4  # 16 kW spike for 30 min
        pv_kwh = [0.0] * n_steps
        imp_prices = [-0.05, -0.05] + [0.22] * (n_steps - 2)
        exp_prices = [0.05] * n_steps

        inputs = ProblemInputs(
            environment_id=2,
            horizon_hours=4,
            step_minutes=15,
            pv_forecast_p50=pv_kwh,
            demand_forecast=demand_kwh,
            assets=[_battery(cap_kw=10.0, cap_kwh=20.0)],
            tariffs=TariffSchedule(
                import_prices=imp_prices,
                export_prices=exp_prices,
                step_minutes=15,
                demand_charge_eur_per_kw=10.0,
            ),
            grid_limit_kw=50.0,
        )

        sol = solve_milp(inputs, initial_soc=10.0)
        assert sol.status == "optimal"
        assert len(sol.dispatch) == n_steps
        # Battery shaves the 16 kW spike down significantly
        assert sol.kpis.peak_import_kw < 10.0
        for step in sol.dispatch:
            # Complementarity preserved: never simultaneously import & export
            assert not (step.grid_import_kw > 1e-5 and step.grid_export_kw > 1e-5)

    def test_negative_or_non_finite_demand_charge_rejected(self) -> None:
        with pytest.raises(ValueError):
            TariffSchedule(demand_charge_eur_per_kw=-1.0)
        with pytest.raises(ValueError):
            TariffSchedule(demand_charge_eur_per_kw=math.nan)
        with pytest.raises(ValueError):
            TariffSchedule(demand_charge_eur_per_kw=True)  # type: ignore[arg-type]


class TestCsvPriceStripParsing:
    """Validate CSV price-strip parser across EUR/kWh, EUR/MWh, delimiters, and errors."""

    def test_parse_eur_per_kwh_with_export(self) -> None:
        csv_text = (
            "timestamp,import_price_eur_kwh,export_price_eur_kwh\n"
            "2026-01-01T00:00:00Z,0.12,0.05\n"
            "2026-01-01T01:00:00Z,0.18,0.06\n"
            "2026-01-01T02:00:00Z,-0.02,0.01\n"
        )
        parsed = parse_price_strip_csv(csv_text)
        assert parsed["row_count"] == 3
        assert parsed["price_unit_detected"] == "eur_per_kwh"
        assert parsed["has_export_prices"] is True
        assert parsed["import_prices_eur_per_kwh"] == [0.12, 0.18, -0.02]
        assert parsed["export_prices_eur_per_kwh"] == [0.05, 0.06, 0.01]
        assert parsed["min_price_eur_per_kwh"] == pytest.approx(-0.02)
        assert parsed["max_price_eur_per_kwh"] == pytest.approx(0.18)

    def test_parse_eur_per_mwh_and_semicolon_bom(self) -> None:
        csv_text = (
            "\ufefftimestamp;price_eur_mwh\n"
            "2026-01-01T00:00:00Z;85.5\n"
            "2026-01-01T01:00:00Z;240.0\n"
        )
        parsed = parse_price_strip_csv(csv_text)
        assert parsed["price_unit_detected"] == "eur_per_mwh"
        assert parsed["has_export_prices"] is False
        assert parsed["import_prices_eur_per_kwh"] == [0.0855, 0.24]

    def test_rejects_empty_and_non_finite_csv(self) -> None:
        with pytest.raises(TariffServiceError) as exc_empty:
            parse_price_strip_csv("   \n")
        assert exc_empty.value.status_code == 422

        with pytest.raises(TariffServiceError) as exc_nan:
            parse_price_strip_csv("timestamp,import_price_eur_kwh\n00:00,NaN\n")
        assert exc_nan.value.status_code == 422

        with pytest.raises(TariffServiceError) as exc_missing_col:
            parse_price_strip_csv("timestamp,load_kw\n00:00,5.0\n")
        assert exc_missing_col.value.status_code == 422


class TestTouExpansionAndPureEvaluation:
    """Validate ToU window expansion and pure dispatch to tariff_structures."""

    def test_expand_tou_windows_with_wraparound_and_seasonal_multiplier(self) -> None:
        config = {
            "base_rate_eur_per_kwh": 0.20,
            "windows": [
                {
                    "label": "Peak",
                    "start_hour": 17,
                    "end_hour": 21,
                    "rate_eur_per_kwh": 0.40,
                },
                {
                    "label": "Night",
                    "start_hour": 23,
                    "end_hour": 6,
                    "rate_eur_per_kwh": 0.10,
                },
            ],
            "seasonal_multipliers": {"1": 1.1},
        }
        prices = expand_tou_price_series(config, 24, dt_hours=1.0)
        assert len(prices) == 24
        # Hour 0 -> Night (0.10 * 1.1 = 0.11)
        assert prices[0] == pytest.approx(0.11)
        # Hour 5 -> Night
        assert prices[5] == pytest.approx(0.11)
        # Hour 12 -> Base (0.20 * 1.1 = 0.22)
        assert prices[12] == pytest.approx(0.22)
        # Hour 18 -> Peak (0.40 * 1.1 = 0.44)
        assert prices[18] == pytest.approx(0.44)
        # Hour 23 -> Night wrap-around
        assert prices[23] == pytest.approx(0.11)

    def test_evaluate_pure_across_tariff_types(self) -> None:
        import_kw = [3.0] * 17 + [14.0, 12.0] + [3.0] * 5
        export_kw = [0.0] * 11 + [2.0, 2.0, 2.0] + [0.0] * 10

        for country, ttype, demand_charge in [
            ("NL", "nl_kwmax", 38.0),
            ("BE", "be_vreg", 41.0),
            ("SE", "se_effektavgift", 7.0),
            ("NL", "tou_windows", 5.0),
        ]:
            profile = TariffProfile(
                id=1,
                user_id=1,
                workspace_id=None,
                name=f"Test {ttype}",
                country=country,
                tariff_type=ttype,
                currency="EUR",
                demand_charge_eur_per_kw=demand_charge,
                fixed_monthly_eur=15.0,
                feed_in_eur_per_kwh=0.07,
                config_json=(
                    {
                        "base_rate_eur_per_kwh": 0.18,
                        "windows": [
                            {
                                "label": "Peak",
                                "start_hour": 17,
                                "end_hour": 21,
                                "rate_eur_per_kwh": 0.36,
                            }
                        ],
                    }
                    if ttype == "tou_windows"
                    else {}
                ),
            )
            res = evaluate_tariff_profile_pure(
                profile, import_kw=import_kw, export_kw=export_kw, dt_hours=1.0
            )
            assert res.reconciled is True
            assert res.total_bill_eur > 0.0
            assert res.capacity_peak_cost_eur > 0.0
            assert res.peak_import_kw == pytest.approx(14.0)
