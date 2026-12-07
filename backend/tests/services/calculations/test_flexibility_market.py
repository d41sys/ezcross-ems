"""Unit, physics, and purity tests for European 15-min MTU flexibility market engine.

Covers:
- ADR 0001 grid-centric flexibility directionality across all asset types
- Befo factory hard zero-export constraint (``grid_export_limit_kw = 0.0``)
  and site grid import limits
- Pointwise monotonicity invariant:
  ``0 <= conservative <= stochastic <= nominal`` at every 15-min interval
- Static Market Eligibility across NL (TenneT / GOPACS), SE (SvK), and
  BE (Elia) for FCR, aFRR, mFRR, DAY_AHEAD, INTRADAY, and CONGESTION_MANAGEMENT
- 96-step 15-min MTU energy integration (``kW * 0.25 h = kWh``) and BRP
  imbalance settlement (single-price EBGL, dual-price, symmetric penalty)
- ADR 0003 strict separation of ``market_revenue_eur`` vs ``avoided_cost_eur``
  and explicit deltas vs baseline
- Defensive validation of empty, zero, negative, mismatched, and non-finite inputs
- AST purity guard proving zero DB / ORM / FastAPI / network imports
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from app.services.calculations.flexibility_market import (
    _extract_response_qualified_series,
    compute_flexibility_region,
    evaluate_market_eligibility,
    settle_brp_imbalance_and_valuation,
)

# ---------------------------------------------------------------------------
# AST Purity Guard (AGENTS.md & Issue #117)
# ---------------------------------------------------------------------------

_FORBIDDEN_IMPORT_ROOTS: frozenset[str] = frozenset(
    {
        "sqlalchemy",
        "asyncpg",
        "alembic",
        "fastapi",
        "starlette",
        "httpx",
        "requests",
        "urllib",
        "socket",
        "celery",
        "redis",
        "app",
    }
)


def test_module_ast_purity_zero_db_or_network_imports() -> None:
    module_path = (
        Path(__file__).resolve().parents[3]
        / "app"
        / "services"
        / "calculations"
        / "flexibility_market.py"
    )
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_roots.add(node.module.split(".")[0])

    forbidden_found = imported_roots & _FORBIDDEN_IMPORT_ROOTS
    assert forbidden_found == set(), f"Forbidden imports detected: {forbidden_found}"


# ---------------------------------------------------------------------------
# ADR 0001: Grid-Centric Flexibility Directionality
# ---------------------------------------------------------------------------


class TestADR0001Directionality:
    def test_bess_discharge_is_flex_up_and_charge_is_flex_down(self) -> None:
        # BESS at min_soc=0.10 cannot discharge (flex_up=0) but can charge (flex_down>0)
        empty_bess = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "bess_empty",
                        "asset_type": "BESS",
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 100.0,
                        "soc": 0.10,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                    }
                ],
            }
        )
        assert all(v == pytest.approx(0.0) for v in empty_bess["nominal_flex_up_kw"])
        assert all(v == pytest.approx(50.0) for v in empty_bess["nominal_flex_down_kw"])

        # BESS at max_soc=0.90 can discharge (flex_up>0) but cannot charge (flex_down=0)
        full_bess = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "bess_full",
                        "asset_type": "BATTERY",  # alias check
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 100.0,
                        "soc": 0.90,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                    }
                ],
            }
        )
        assert all(v == pytest.approx(50.0) for v in full_bess["nominal_flex_up_kw"])
        assert all(v == pytest.approx(0.0) for v in full_bess["nominal_flex_down_kw"])

    def test_bess_soc_energy_cap_limits_power_at_15min_mtu(self) -> None:
        # 100 kWh BESS at soc=0.12 (min_soc=0.10), discharge_eff=1.0 -> 2 kWh usable
        # Over 15 min (0.25 h), max discharge power = 2 / 0.25 = 8.0 kW (< 50 kW inverter)
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "bess_low_soc",
                        "asset_type": "BESS",
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 100.0,
                        "soc": 0.12,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                    }
                ],
            }
        )
        assert res["nominal_flex_up_kw"][0] == pytest.approx(8.0)
        assert res["nominal_flex_down_kw"][0] == pytest.approx(50.0)

    def test_bess_baseline_charging_and_discharging_offsets(self) -> None:
        # BESS discharging 20 kW baseline (50 kW rated): +30 kW flex_up, 70 kW flex_down
        res = compute_flexibility_region(
            {
                "horizon_steps": 1,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "bess_active",
                        "asset_type": "BESS",
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 200.0,
                        "soc": 0.50,
                        "baseline_discharge_kw": 20.0,
                        "baseline_charge_kw": 0.0,
                    }
                ],
            }
        )
        assert res["nominal_flex_up_kw"] == [pytest.approx(30.0)]
        assert res["nominal_flex_down_kw"] == [pytest.approx(70.0)]

    def test_ev_and_heat_pump_shedding_is_flex_up_and_ramp_up_is_flex_down(
        self,
    ) -> None:
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "ev_1",
                        "asset_type": "EV_CHARGER",
                        "capacity_kw": 22.0,
                        "baseline_power_kw": 10.0,
                    },
                    {
                        "asset_id": "hp_1",
                        "asset_type": "HEAT_PUMP",
                        "capacity_kw": 15.0,
                        "baseline_power_kw": 6.0,
                        "min_power_kw": 2.0,
                    },
                ],
            }
        )
        # EV: shed 10 -> 0 (+10 up), ramp 10 -> 22 (+12 down)
        # HP: shed 6 -> 2 (+4 up), ramp 6 -> 15 (+9 down)
        assert res["nominal_flex_up_kw"] == [pytest.approx(14.0)] * 4
        assert res["nominal_flex_down_kw"] == [pytest.approx(21.0)] * 4

    def test_ev_v2g_adds_discharge_to_flex_up(self) -> None:
        res = compute_flexibility_region(
            {
                "horizon_steps": 2,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "ev_v2g",
                        "asset_type": "EV_CHARGER",
                        "capacity_kw": 11.0,
                        "baseline_power_kw": 5.0,
                        "v2g_enabled": True,
                        "v2g_power_kw": 11.0,
                        "energy_capacity_kwh": 60.0,
                        "soc": 0.60,
                        "min_soc": 0.20,
                    }
                ],
            }
        )
        # Shedding 5 kW charging + 11 kW V2G discharge = 16 kW flex_up; ramp 5->11 = 6 kW flex_down
        assert res["nominal_flex_up_kw"] == [pytest.approx(16.0)] * 2
        assert res["nominal_flex_down_kw"] == [pytest.approx(6.0)] * 2

    def test_solar_pv_curtailment_is_flex_down_and_release_is_flex_up(self) -> None:
        # Uncurtailed PV (baseline == available = 80 kW): 0 flex_up, 80 kW flex_down
        uncurtailed = compute_flexibility_region(
            {
                "horizon_steps": 2,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "pv_1",
                        "asset_type": "SOLAR_PV",
                        "baseline_power_kw": 80.0,
                    }
                ],
            }
        )
        assert uncurtailed["nominal_flex_up_kw"] == [pytest.approx(0.0)] * 2
        assert uncurtailed["nominal_flex_down_kw"] == [pytest.approx(80.0)] * 2

        # Curtailed PV (available = 100 kW, baseline = 70 kW): 30 kW flex_up, 70 kW flex_down
        curtailed = compute_flexibility_region(
            {
                "horizon_steps": 2,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "pv_curtailed",
                        "asset_type": "SOLAR_PV",
                        "available_power_kw": 100.0,
                        "baseline_power_kw": 70.0,
                    }
                ],
            }
        )
        assert curtailed["nominal_flex_up_kw"] == [pytest.approx(30.0)] * 2
        assert curtailed["nominal_flex_down_kw"] == [pytest.approx(70.0)] * 2

    def test_chp_boiler_thermal_storage_and_p2x_directionality(self) -> None:
        res = compute_flexibility_region(
            {
                "horizon_steps": 2,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "chp_1",
                        "asset_type": "CHP",
                        "capacity_kw": 100.0,
                        "baseline_power_kw": 60.0,
                        "min_modulation_fraction": 0.30,  # min 30 kW -> 40 up, 30 down
                    },
                    {
                        "asset_id": "boiler_1",
                        "asset_type": "BOILER",
                        "capacity_kw": 40.0,
                        "baseline_power_kw": 10.0,  # 10 up (shed), 30 down (ramp)
                    },
                    {
                        "asset_id": "p2x_1",
                        "asset_type": "P2X",
                        "capacity_kw": 50.0,
                        "baseline_power_kw": 25.0,  # 25 up (shed), 25 down (ramp)
                    },
                    {
                        "asset_id": "tes_1",
                        "asset_type": "THERMAL_STORAGE",
                        "capacity_kw": 20.0,
                        "energy_capacity_kwh": 200.0,
                        "soc": 0.50,
                        "cop": 2.0,  # plenty of thermal energy -> 20 up, 20 down
                    },
                ],
            }
        )
        assert (
            res["nominal_flex_up_kw"] == [pytest.approx(40.0 + 10.0 + 25.0 + 20.0)] * 2
        )
        assert (
            res["nominal_flex_down_kw"]
            == [pytest.approx(30.0 + 30.0 + 25.0 + 20.0)] * 2
        )


# ---------------------------------------------------------------------------
# Hard Grid Constraints (Befo Factory Zero-Export & Import Caps)
# ---------------------------------------------------------------------------


class TestGridConnectionLimits:
    def test_befo_zero_export_limit_caps_flex_up_so_net_injection_never_exceeds_zero(
        self,
    ) -> None:
        # Befo factory: 50 kW BESS + 168 kWp PV, net-congested zero-export limit = 0.0 kW.
        # Baseline net grid import varies across 4 intervals: [80, 30, 0, -5] kW.
        baseline_net = [80.0, 30.0, 0.0, -5.0]
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "grid_export_limit_kw": 0.0,
                "baseline_net_grid_kw": baseline_net,
                "assets": [
                    {
                        "asset_id": "befo_bess",
                        "asset_type": "BESS",
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 100.0,
                        "soc": 0.60,
                    }
                ],
            }
        )
        assert res["zero_export_enforced"] is True
        # t=0: base=80 -> up capped at min(50, 80+0)=50 (new net = +30 >= 0)
        # t=1: base=30 -> up capped at min(50, 30+0)=30 (new net = 0 >= 0)
        # t=2: base=0  -> up capped at 0 (cannot export!)
        # t=3: base=-5 -> already exporting, max_grid_up = max(0, -5 + 0) = 0
        assert res["nominal_flex_up_kw"] == [
            pytest.approx(50.0),
            pytest.approx(30.0),
            pytest.approx(0.0),
            pytest.approx(0.0),
        ]
        assert res["summary"]["export_clipped_intervals"] == 3

        # Verify no region causes net injection beyond 0 kW when baseline >= 0
        for t in range(3):
            for key in (
                "nominal_flex_up_kw",
                "stochastic_flex_up_kw",
                "conservative_flex_up_kw",
            ):
                resulting_net_grid = baseline_net[t] - res[key][t]
                assert resulting_net_grid >= -1e-9

    def test_grid_import_limit_caps_flex_down(self) -> None:
        baseline_net = [40.0, 85.0, 100.0, 110.0]
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "grid_import_limit_kw": 100.0,
                "baseline_net_grid_kw": baseline_net,
                "assets": [
                    {
                        "asset_id": "bess_1",
                        "asset_type": "BESS",
                        "capacity_kw": 50.0,
                        "energy_capacity_kwh": 200.0,
                        "soc": 0.50,
                    }
                ],
            }
        )
        assert res["nominal_flex_down_kw"] == [
            pytest.approx(50.0),
            pytest.approx(15.0),
            pytest.approx(0.0),
            pytest.approx(0.0),
        ]
        assert res["summary"]["import_clipped_intervals"] == 3
        for t in range(3):
            assert baseline_net[t] + res["nominal_flex_down_kw"][t] <= 100.0 + 1e-9


# ---------------------------------------------------------------------------
# Monotonicity Invariant: 0 <= conservative <= stochastic <= nominal
# ---------------------------------------------------------------------------


class TestFlexibilityRegionMonotonicity:
    @pytest.mark.parametrize("confidence_level", [0.50, 0.80, 0.90, 0.95, 0.99])
    def test_monotonicity_across_96_intervals_and_confidence_levels(
        self, confidence_level: float
    ) -> None:
        horizon = 96
        baseline_net = [
            40.0 + 30.0 * math.sin(2.0 * math.pi * t / horizon) for t in range(horizon)
        ]
        uncertainty = [3.0 + (t % 5) * 1.5 for t in range(horizon)]

        res = compute_flexibility_region(
            {
                "horizon_steps": horizon,
                "timestep_minutes": 15,
                "grid_import_limit_kw": 120.0,
                "grid_export_limit_kw": 20.0,
                "baseline_net_grid_kw": baseline_net,
                "uncertainty_std_kw": uncertainty,
                "confidence_level": confidence_level,
                "assets": [
                    {
                        "asset_id": "bess",
                        "asset_type": "BESS",
                        "capacity_kw": 60.0,
                        "energy_capacity_kwh": 150.0,
                        "soc": 0.50,
                        "uncertainty_std_kw": 2.0,
                    },
                    {
                        "asset_id": "ev",
                        "asset_type": "EV_CHARGER",
                        "capacity_kw": 44.0,
                        "baseline_power_kw": 20.0,
                        "availability": [
                            0.8 if (t < 32 or t >= 72) else 0.3 for t in range(horizon)
                        ],
                    },
                ],
            }
        )

        assert res["horizon_steps"] == 96
        assert res["dt_hours"] == pytest.approx(0.25)

        for t in range(horizon):
            assert (
                0.0
                <= res["conservative_flex_up_kw"][t]
                <= res["stochastic_flex_up_kw"][t]
                <= res["nominal_flex_up_kw"][t]
            )
            assert (
                0.0
                <= res["conservative_flex_down_kw"][t]
                <= res["stochastic_flex_down_kw"][t]
                <= res["nominal_flex_down_kw"][t]
            )

    def test_explicit_worst_case_margin_respects_monotonicity_even_when_smaller_than_z_sigma(
        self,
    ) -> None:
        # Even if worst_case_margin_kw (2.0) < z * sigma (1.2816 * 10 = 12.82),
        # conservative is strictly clamped to <= stochastic.
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "uncertainty_std_kw": 10.0,
                "confidence_level": 0.90,
                "worst_case_margin_kw": 2.0,
                "assets": [
                    {
                        "asset_id": "bess",
                        "asset_type": "BESS",
                        "capacity_kw": 100.0,
                        "energy_capacity_kwh": 400.0,
                        "soc": 0.50,
                    }
                ],
            }
        )
        for t in range(4):
            assert res["stochastic_flex_up_kw"][t] == pytest.approx(
                100.0 - 1.28155 * 10.0, abs=1e-2
            )
            assert res["conservative_flex_up_kw"][t] <= res["stochastic_flex_up_kw"][t]

    def test_explicit_large_worst_case_margin_strictly_below_stochastic(self) -> None:
        res = compute_flexibility_region(
            {
                "horizon_steps": 4,
                "timestep_minutes": 15,
                "uncertainty_std_kw": 5.0,
                "confidence_level": 0.90,
                "worst_case_margin_kw": 25.0,
                "assets": [
                    {
                        "asset_id": "bess",
                        "asset_type": "BESS",
                        "capacity_kw": 100.0,
                        "energy_capacity_kwh": 400.0,
                        "soc": 0.50,
                    }
                ],
            }
        )
        assert res["nominal_flex_up_kw"][0] == pytest.approx(100.0)
        assert res["stochastic_flex_up_kw"][0] == pytest.approx(
            100.0 - 1.28155 * 5.0, abs=1e-2
        )
        assert res["conservative_flex_up_kw"][0] == pytest.approx(75.0)
        assert (
            res["conservative_flex_up_kw"][0]
            < res["stochastic_flex_up_kw"][0]
            < res["nominal_flex_up_kw"][0]
        )


# ---------------------------------------------------------------------------
# Static Market Eligibility (NL, SE, BE x 6 Market Services)
# ---------------------------------------------------------------------------


class TestMarketEligibility:
    def _large_fast_region(self, capacity_kw: float = 6000.0) -> dict[str, object]:
        return compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "utility_bess",
                        "asset_type": "BESS",
                        "capacity_kw": capacity_kw,
                        "energy_capacity_kwh": capacity_kw * 4.0,
                        "soc": 0.50,
                        "response_time_s": 2.0,
                    }
                ],
            }
        )

    @pytest.mark.parametrize("country", ["NL", "SE", "BE"])
    def test_large_fast_symmetric_portfolio_qualifies_for_all_six_services(
        self, country: str
    ) -> None:
        region = self._large_fast_region(capacity_kw=6000.0)
        elig = evaluate_market_eligibility(region, country)

        expected_services = [
            "FCR",
            "aFRR",
            "mFRR",
            "DAY_AHEAD",
            "INTRADAY",
            "CONGESTION_MANAGEMENT",
        ]
        assert elig["country"] == country
        assert elig["eligible_services"] == expected_services
        for svc in expected_services:
            assert elig["services"][svc]["eligible"] is True
            assert elig["services"][svc]["unmet_requirements"] == []

    def test_nl_fcr_requires_symmetry_while_se_fcr_allows_asymmetric_fcr_d(
        self,
    ) -> None:
        # Pure PV curtailment: 200 kW flex_down, 0 kW flex_up, fast 5s inverter
        pv_region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "pv_park",
                        "asset_type": "SOLAR_PV",
                        "baseline_power_kw": 200.0,
                        "response_time_s": 5.0,
                    }
                ],
            }
        )

        nl_elig = evaluate_market_eligibility(pv_region, "NL")
        assert nl_elig["services"]["FCR"]["eligible"] is False
        assert any(
            "symmetric" in r.lower()
            for r in nl_elig["services"]["FCR"]["unmet_requirements"]
        )
        # Still qualifies for asymmetric NL DAY_AHEAD, INTRADAY, and GOPACS CONGESTION_MANAGEMENT
        assert nl_elig["services"]["DAY_AHEAD"]["eligible"] is True
        assert nl_elig["services"]["INTRADAY"]["eligible"] is True
        assert nl_elig["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True

        se_elig = evaluate_market_eligibility(pv_region, "SE")
        # SE FCR-D is asymmetric (0.1 MW, 20 min = 2 intervals), so 200 kW down qualifies
        assert se_elig["services"]["FCR"]["eligible"] is True
        assert se_elig["services"]["FCR"]["eligible_directions"] == ["down"]
        assert "FCR-D" in se_elig["services"]["FCR"]["notes"]
        assert "FCR-N" in se_elig["services"]["FCR"]["notes"]

        # BE FCR requires symmetric 1 MW -> fails both symmetry and min bid
        be_elig = evaluate_market_eligibility(pv_region, "BE")
        assert be_elig["services"]["FCR"]["eligible"] is False
        assert len(be_elig["services"]["FCR"]["unmet_requirements"]) >= 1

    def test_country_threshold_differences_nl_se_be(self) -> None:
        # 2000 kW fast symmetric BESS:
        # - NL: passes all 6 (mFRR=1000, aFRR=1000, FCR=100, GOPACS=50)
        # - BE: passes all 6 (FCR=1000, aFRR=1000, mFRR=1000, CM=100)
        # - SE: passes FCR/aFRR/DA/ID/CM, FAILS mFRR (SvK requires 5000 kW!)
        region = self._large_fast_region(capacity_kw=2000.0)
        nl = evaluate_market_eligibility(region, "NL")
        be = evaluate_market_eligibility(region, "BE")
        se = evaluate_market_eligibility(region, "SE")

        assert nl["services"]["mFRR"]["eligible"] is True
        assert be["services"]["mFRR"]["eligible"] is True
        assert se["services"]["mFRR"]["eligible"] is False
        assert any(
            "5000.0 kW" in r for r in se["services"]["mFRR"]["unmet_requirements"]
        )

        # 60 kW symmetric BESS in NL qualifies ONLY for GOPACS (50 kW), fails FCR/DA/ID (100 kW)
        small_region = self._large_fast_region(capacity_kw=60.0)
        nl_small = evaluate_market_eligibility(small_region, "NL")
        assert nl_small["eligible_services"] == ["CONGESTION_MANAGEMENT"]
        be_small = evaluate_market_eligibility(small_region, "BE")
        assert be_small["eligible_services"] == []

    def test_slow_chp_fails_fcr_activation_time_but_passes_afrr_and_mfrr(self) -> None:
        # 2 MW CHP with 300s response time: too slow for FCR (30s), ok for aFRR (300s) & mFRR (750s)
        chp_region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "campus_chp",
                        "asset_type": "CHP",
                        "capacity_kw": 3000.0,
                        "baseline_power_kw": 1500.0,
                        "response_time_s": 300.0,
                    }
                ],
            }
        )
        nl_elig = evaluate_market_eligibility(chp_region, "NL")
        assert nl_elig["services"]["FCR"]["eligible"] is False
        assert any(
            "response time" in r.lower() and "30.0 s" in r
            for r in nl_elig["services"]["FCR"]["unmet_requirements"]
        )
        assert nl_elig["services"]["aFRR"]["eligible"] is True
        assert nl_elig["services"]["mFRR"]["eligible"] is True

    def test_short_horizon_and_energy_limited_storage_fail_sustained_duration(
        self,
    ) -> None:
        # 2 intervals = 30 min horizon -> cannot satisfy 60 min CONGESTION_MANAGEMENT
        short_region = compute_flexibility_region(
            {
                "horizon_steps": 2,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess",
                        "asset_type": "BESS",
                        "capacity_kw": 120.0,
                        "energy_capacity_kwh": 500.0,
                        "soc": 0.50,
                    }
                ],
            }
        )
        nl_short = evaluate_market_eligibility(short_region, "NL")
        assert nl_short["services"]["FCR"]["eligible"] is True
        assert nl_short["services"]["CONGESTION_MANAGEMENT"]["eligible"] is False
        assert any(
            "shorter than required sustained duration" in r.lower()
            for r in nl_short["services"]["CONGESTION_MANAGEMENT"]["unmet_requirements"]
        )

        # Tiny energy battery (100 kW inverter, only 40 kWh usable energy -> max 40 kW over 1h)
        # Qualifies for 15-min FCR (100 kW needs 25 kWh <= 40 kWh) but FAILS 60-min GOPACS (50 kW)
        energy_limited = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "tiny_bess",
                        "asset_type": "BESS",
                        "capacity_kw": 100.0,
                        "energy_capacity_kwh": 100.0,
                        "soc": 0.50,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                    }
                ],
            }
        )
        nl_energy = evaluate_market_eligibility(energy_limited, "NL")
        assert nl_energy["services"]["FCR"]["eligible"] is True
        assert nl_energy["services"]["CONGESTION_MANAGEMENT"]["eligible"] is False
        assert nl_energy["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(40.0)

    def test_compact_flex_region_dict_without_per_asset_is_supported(self) -> None:
        compact = {
            "timestep_minutes": 15,
            "conservative_flex_up_kw": [150.0] * 4,
            "conservative_flex_down_kw": [150.0] * 4,
            "response_time_s": 5.0,
        }
        elig = evaluate_market_eligibility(compact, "NL")
        assert elig["services"]["FCR"]["eligible"] is True
        assert elig["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True

        slow_compact = {**compact, "response_time_s": 120.0}
        slow_elig = evaluate_market_eligibility(slow_compact, "NL")
        assert slow_elig["services"]["FCR"]["eligible"] is False
        assert slow_elig["services"]["aFRR"]["eligible"] is False  # < 1000 kW

    def test_single_offline_interval_does_not_zero_out_remaining_horizon_eligibility(
        self,
    ) -> None:
        # Exact reproducer: BESS 500 kW / 1000 kWh, soc=0.5, offline only on step 7
        region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "assets": [
                    {
                        "asset_id": "bess_offline_slot",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "soc": 0.5,
                        "availability": [1, 1, 1, 1, 1, 1, 1, 0],
                    }
                ],
            }
        )

        asset_entry = region["per_asset"][0]
        # Backward-compatible scalar summary still reports horizon minimum (0.0)
        assert asset_entry["available_energy_up_kwh"] == pytest.approx(0.0)
        assert asset_entry["available_energy_down_kwh"] == pytest.approx(0.0)
        # Per-interval usable energy series preserves intervals 0..6 and zeroes only step 7
        assert len(asset_entry["available_energy_up_kwh_series"]) == 8
        assert all(e > 0.0 for e in asset_entry["available_energy_up_kwh_series"][:7])
        assert asset_entry["available_energy_up_kwh_series"][7] == pytest.approx(0.0)
        assert all(e > 0.0 for e in asset_entry["available_energy_down_kwh_series"][:7])
        assert asset_entry["available_energy_down_kwh_series"][7] == pytest.approx(0.0)

        # Verify per-interval qualified series is positive on 0..6 and 0.0 at interval 7
        q_up, q_down, _, has_fast = _extract_response_qualified_series(
            flex_region=region,
            base_up=region["conservative_flex_up_kw"],
            base_down=region["conservative_flex_down_kw"],
            nominal_up=region["nominal_flex_up_kw"],
            nominal_down=region["nominal_flex_down_kw"],
            max_activation_time_s=30.0,
            sustained_duration_hours=0.25,
        )
        assert has_fast is True
        assert all(v == pytest.approx(450.0) for v in q_up[:7])
        assert all(v == pytest.approx(450.0) for v in q_down[:7])
        assert q_up[7] == pytest.approx(0.0)
        assert q_down[7] == pytest.approx(0.0)

        elig = evaluate_market_eligibility(region, "NL")
        for svc in ("FCR", "DAY_AHEAD", "INTRADAY", "CONGESTION_MANAGEMENT"):
            assert elig["services"][svc]["eligible"] is True, svc
        assert elig["services"]["FCR"]["qualified_symmetric_kw"] == pytest.approx(450.0)
        assert elig["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(380.0 * 0.9)

    def test_soc_touching_min_or_max_bound_on_one_step_preserves_other_intervals(
        self,
    ) -> None:
        # Step 7 touches min_soc=0.10 while steps 0..6 sit at soc=0.50
        min_bound_region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess_min_touch",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                        "soc": [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.10],
                    }
                ],
            }
        )
        elig_min = evaluate_market_eligibility(min_bound_region, "NL")
        assert elig_min["services"]["FCR"]["eligible"] is True
        assert elig_min["services"]["FCR"]["qualified_symmetric_kw"] == pytest.approx(
            500.0
        )
        assert elig_min["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_min["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(400.0)

        # Step 7 touches max_soc=0.90 while steps 0..6 sit at soc=0.50
        max_bound_region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess_max_touch",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                        "soc": [0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.90],
                    }
                ],
            }
        )
        elig_max = evaluate_market_eligibility(max_bound_region, "NL")
        assert elig_max["services"]["FCR"]["eligible"] is True
        assert elig_max["services"]["FCR"]["qualified_symmetric_kw"] == pytest.approx(
            500.0
        )
        assert elig_max["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_max["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_down_kw"
        ] == pytest.approx(400.0)

        # Controllable load with energy buffer offline on one step still qualifies on 0..6
        hp_region = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "hp_buffered",
                        "asset_type": "HEAT_PUMP",
                        "capacity_kw": 200.0,
                        "baseline_power_kw": 120.0,
                        "energy_capacity_kwh": 500.0,
                        "soc": 0.60,
                        "min_soc": 0.20,
                        "max_soc": 0.90,
                        "availability": [1, 1, 1, 1, 1, 1, 1, 0],
                    }
                ],
            }
        )
        elig_hp = evaluate_market_eligibility(hp_region, "NL")
        assert elig_hp["services"]["DAY_AHEAD"]["eligible"] is True
        assert elig_hp["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_hp["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(120.0)

    def test_baseline_charge_and_discharge_curtailment_at_soc_bounds(self) -> None:
        # BESS at min_soc=0.10 (zero stored discharge energy) charging at 200 kW:
        # stopping baseline charging yields 200 kW upward flex with zero stored energy.
        charging_at_min = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess_chg_at_min",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                        "soc": [0.10] * 8,
                        "baseline_charge_kw": 200.0,
                    }
                ],
            }
        )
        elig_chg = evaluate_market_eligibility(charging_at_min, "NL")
        assert elig_chg["services"]["FCR"]["eligible"] is True
        assert elig_chg["services"]["FCR"]["qualified_flex_up_kw"] == pytest.approx(
            200.0
        )
        assert elig_chg["services"]["FCR"]["qualified_symmetric_kw"] == pytest.approx(
            200.0
        )
        assert elig_chg["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_chg["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(200.0)
        assert elig_chg["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_down_kw"
        ] == pytest.approx(300.0)

        # BESS at max_soc=0.90 (zero charging headroom) discharging at 200 kW:
        # stopping baseline discharging yields 200 kW downward flex with zero headroom.
        discharging_at_max = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess_dis_at_max",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                        "soc": [0.90] * 8,
                        "baseline_discharge_kw": 200.0,
                    }
                ],
            }
        )
        elig_dis = evaluate_market_eligibility(discharging_at_max, "NL")
        assert elig_dis["services"]["FCR"]["eligible"] is True
        assert elig_dis["services"]["FCR"]["qualified_flex_down_kw"] == pytest.approx(
            200.0
        )
        assert elig_dis["services"]["FCR"]["qualified_symmetric_kw"] == pytest.approx(
            200.0
        )
        assert elig_dis["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_dis["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(300.0)
        assert elig_dis["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_down_kw"
        ] == pytest.approx(200.0)

        # Partial stored energy (40 kWh) + 200 kW baseline charging:
        # 15-min FCR up = 200 + 40/0.25 = 360 kW; 1-hour CM up = 200 + 40/1.0 = 240 kW
        partial_charging = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "bess_partial_chg",
                        "asset_type": "BESS",
                        "capacity_kw": 500.0,
                        "energy_capacity_kwh": 1000.0,
                        "min_soc": 0.10,
                        "max_soc": 0.90,
                        "discharge_efficiency": 1.0,
                        "charge_efficiency": 1.0,
                        "soc": [0.14] * 8,
                        "baseline_charge_kw": 200.0,
                    }
                ],
            }
        )
        elig_partial = evaluate_market_eligibility(partial_charging, "NL")
        assert elig_partial["services"]["FCR"]["qualified_flex_up_kw"] == pytest.approx(
            360.0
        )
        assert elig_partial["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(240.0)

        # V2G EV charger at min_soc shedding 120 kW charging qualifies for 1-hour CM
        v2g_at_min = compute_flexibility_region(
            {
                "horizon_steps": 8,
                "timestep_minutes": 15,
                "reserve_margin_fraction": 0.0,
                "assets": [
                    {
                        "asset_id": "ev_v2g_min",
                        "asset_type": "EV_CHARGER",
                        "capacity_kw": 200.0,
                        "baseline_power_kw": 120.0,
                        "v2g_enabled": True,
                        "v2g_power_kw": 100.0,
                        "energy_capacity_kwh": 500.0,
                        "min_soc": 0.20,
                        "max_soc": 0.90,
                        "soc": [0.20] * 8,
                    }
                ],
            }
        )
        elig_v2g = evaluate_market_eligibility(v2g_at_min, "NL")
        assert elig_v2g["services"]["CONGESTION_MANAGEMENT"]["eligible"] is True
        assert elig_v2g["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(120.0)

    def test_hand_crafted_per_asset_scalar_energy_fallback_still_works(self) -> None:
        # Backward compatibility: caller dict omits *_series and provides scalar energy only
        hand_crafted = {
            "timestep_minutes": 15,
            "nominal_flex_up_kw": [100.0] * 4,
            "nominal_flex_down_kw": [100.0] * 4,
            "conservative_flex_up_kw": [100.0] * 4,
            "conservative_flex_down_kw": [100.0] * 4,
            "per_asset": [
                {
                    "asset_id": "legacy_bess",
                    "asset_type": "BESS",
                    "response_time_s": 2.0,
                    "nominal_flex_up_kw": [100.0] * 4,
                    "nominal_flex_down_kw": [100.0] * 4,
                    "available_energy_up_kwh": 40.0,
                    "available_energy_down_kwh": 40.0,
                }
            ],
        }
        elig = evaluate_market_eligibility(hand_crafted, "NL")
        assert elig["services"]["FCR"]["eligible"] is True
        assert elig["services"]["CONGESTION_MANAGEMENT"]["eligible"] is False
        assert elig["services"]["CONGESTION_MANAGEMENT"][
            "qualified_flex_up_kw"
        ] == pytest.approx(40.0)


# ---------------------------------------------------------------------------
# 15-min MTU BRP Imbalance Settlement & ADR 0003 Economic Valuation
# ---------------------------------------------------------------------------


class TestBRPImbalanceSettlementAndADR0003:
    def test_96_step_15min_mtu_energy_integration_and_brp_imbalance_math(self) -> None:
        # 96 x 15-min intervals = 24 hours; constant +20 kW short deviation
        # Imbalance volume per step = 20 kW * 0.25 h = 5 kWh; total = 96 * 5 = 480 kWh
        # Imbalance price = 150 EUR/MWh = 0.15 EUR/kWh -> cost = 480 * 0.15 = 72.0 EUR
        committed = [100.0] * 96
        actual = [120.0] * 96
        baseline = [120.0] * 96

        res = settle_brp_imbalance_and_valuation(
            {
                "committed_schedule_kw": committed,
                "actual_net_grid_kw": actual,
                "baseline_net_grid_kw": baseline,
                "imbalance_price_eur_per_mwh": 150.0,
                "retail_tariff_eur_per_mwh": 250.0,
                "capacity_payment_eur": 40.0,
                "activation_payment_eur": 10.0,
                "timestep_minutes": 15,
            }
        )
        assert res["horizon_steps"] == 96
        assert res["dt_hours"] == pytest.approx(0.25)
        assert res["deviation_kw"][0] == pytest.approx(20.0)
        assert res["imbalance_volume_kwh"][0] == pytest.approx(5.0)
        assert res["total_imbalance_volume_kwh"] == pytest.approx(480.0)
        assert res["imbalance_cost_eur"] == pytest.approx(72.0)
        assert res["market_revenue_eur"] == pytest.approx(50.0)
        assert res["avoided_cost_eur"] == pytest.approx(0.0)
        assert res["net_economic_benefit_eur"] == pytest.approx(50.0 + 0.0 - 72.0)

    def test_adr0003_strict_separation_of_market_revenue_and_avoided_cost_with_deltas(
        self,
    ) -> None:
        # 4 x 15-min intervals (1 hour total):
        # Baseline imports 100 kW constantly -> 100 kWh @ 250 EUR/MWh = 25.00 EUR retail cost
        # Actual (with BESS self-consumption + peak shaving) imports 80 kW -> 80 kWh @ 250 = 20.00 EUR
        # Avoided cost savings = 25.00 - 20.00 = +5.00 EUR (strictly behind-the-meter!)
        # Market revenue = 12.00 (capacity) + 8.00 (activation) = 20.00 EUR (strictly market cash flow!)
        # Committed = actual = 80 kW -> 0 deviation, 0 imbalance cost
        res = settle_brp_imbalance_and_valuation(
            {
                "committed_schedule_kw": [80.0, 80.0, 80.0, 80.0],
                "actual_net_grid_kw": [80.0, 80.0, 80.0, 80.0],
                "baseline_net_grid_kw": [100.0, 100.0, 100.0, 100.0],
                "imbalance_price_eur_per_mwh": 100.0,
                "retail_tariff_eur_per_mwh": 250.0,
                "export_tariff_eur_per_mwh": 80.0,
                "capacity_payment_eur": 12.0,
                "activation_payment_eur": 8.0,
                "baseline_imbalance_cost_eur": 3.0,
                "timestep_minutes": 15,
            }
        )
        # ADR 0003 strict separation checks
        assert res["capacity_payment_eur"] == pytest.approx(12.0)
        assert res["activation_payment_eur"] == pytest.approx(8.0)
        assert res["market_revenue_eur"] == pytest.approx(20.0)
        assert res["avoided_cost_eur"] == pytest.approx(5.0)
        assert res["market_revenue_eur"] != res["avoided_cost_eur"]
        assert res["imbalance_cost_eur"] == pytest.approx(0.0)
        assert res["net_economic_benefit_eur"] == pytest.approx(25.0)

        # Baseline deltas
        assert res["imbalance_cost_delta_eur"] == pytest.approx(-3.0)
        assert res["net_benefit_delta_eur"] == pytest.approx(20.0 + 5.0 - (-3.0))
        assert res["baseline_peak_demand_kw"] == pytest.approx(100.0)
        assert res["actual_peak_demand_kw"] == pytest.approx(80.0)
        assert res["peak_demand_delta_kw"] == pytest.approx(-20.0)
        assert res["peak_demand_delta_pct"] == pytest.approx(-20.0)

    def test_signed_ebgl_vs_symmetric_penalty_and_dual_pricing(self) -> None:
        # Interval 0: short +20 kW (+5 kWh), price +100 -> +0.50 EUR
        # Interval 1: long  -20 kW (-5 kWh), price +100 -> signed=-0.50 EUR (credit), symmetric=+0.50 EUR
        # Interval 2: long  -20 kW (-5 kWh), price -100 -> signed=+0.50 EUR (pays for dumping surplus), symmetric=+0.50 EUR
        base_payload = {
            "committed_schedule_kw": [50.0, 50.0, 50.0],
            "actual_net_grid_kw": [70.0, 30.0, 30.0],
            "baseline_net_grid_kw": [50.0, 50.0, 50.0],
            "imbalance_price_eur_per_mwh": [100.0, 100.0, -100.0],
            "retail_tariff_eur_per_mwh": 200.0,
            "timestep_minutes": 15,
        }
        signed = settle_brp_imbalance_and_valuation(base_payload)
        assert signed["total_imbalance_volume_kwh"] == pytest.approx(15.0)
        assert signed["net_imbalance_kwh"] == pytest.approx(-5.0)
        assert signed["interval_imbalance_cost_eur"] == [
            pytest.approx(0.50),
            pytest.approx(-0.50),
            pytest.approx(0.50),
        ]
        assert signed["imbalance_cost_eur"] == pytest.approx(0.50)

        sym = settle_brp_imbalance_and_valuation(
            {**base_payload, "settlement_mode": "symmetric_penalty"}
        )
        assert sym["interval_imbalance_cost_eur"] == [
            pytest.approx(0.50),
            pytest.approx(0.50),
            pytest.approx(0.50),
        ]
        assert sym["imbalance_cost_eur"] == pytest.approx(1.50)

        # Dual pricing (shortage = 200 EUR/MWh, surplus = 50 EUR/MWh)
        dual = settle_brp_imbalance_and_valuation(
            {
                "committed_schedule_kw": [50.0, 50.0],
                "actual_net_grid_kw": [70.0, 30.0],
                "imbalance_shortage_price_eur_per_mwh": 200.0,
                "imbalance_surplus_price_eur_per_mwh": 50.0,
                "timestep_minutes": 15,
            }
        )
        # +5 kWh * 0.20 = +1.00; -5 kWh * 0.05 = -0.25 -> total 0.75 EUR
        assert dual["imbalance_cost_eur"] == pytest.approx(0.75)

    def test_export_tariff_and_baseline_committed_schedule_computation(self) -> None:
        # Baseline exports 40 kW (-40) for 4 steps (40 kWh @ 80 EUR/MWh -> -3.20 EUR retail cost)
        # Actual exports 20 kW (-20) for 4 steps (20 kWh @ 80 EUR/MWh -> -1.60 EUR retail cost)
        # Avoided cost = -3.20 - (-1.60) = -1.60 EUR (foregone export revenue)
        res = settle_brp_imbalance_and_valuation(
            {
                "committed_schedule_kw": [-20.0] * 4,
                "actual_net_grid_kw": [-20.0] * 4,
                "baseline_net_grid_kw": [-40.0] * 4,
                "baseline_committed_schedule_kw": [-30.0]
                * 4,  # baseline was long -10 kW/step (-10 kWh total)
                "imbalance_price_eur_per_mwh": 100.0,
                "retail_tariff_eur_per_mwh": 250.0,
                "export_tariff_eur_per_mwh": 80.0,
                "timestep_minutes": 15,
            }
        )
        assert res["baseline_export_kwh"] == pytest.approx(40.0)
        assert res["actual_export_kwh"] == pytest.approx(20.0)
        assert res["avoided_cost_eur"] == pytest.approx(-1.60)
        # Baseline was -10 kWh at +100 EUR/MWh -> baseline imbalance cost = -1.00 EUR
        assert res["baseline_imbalance_cost_eur"] == pytest.approx(-1.00)
        assert res["peak_demand_delta_pct"] == pytest.approx(
            0.0
        )  # zero import peak -> no div/0


# ---------------------------------------------------------------------------
# Defensive Handling of Empty / Zero / Negative / Non-Finite Inputs
# ---------------------------------------------------------------------------


class TestDefensiveInputValidation:
    def test_empty_assets_and_zero_horizon_return_clean_zeroes(self) -> None:
        empty_assets = compute_flexibility_region({"assets": [], "horizon_steps": 4})
        assert empty_assets["nominal_flex_up_kw"] == [0.0, 0.0, 0.0, 0.0]
        assert empty_assets["conservative_flex_down_kw"] == [0.0, 0.0, 0.0, 0.0]
        assert empty_assets["summary"]["fastest_response_time_s"] is None

        elig_empty = evaluate_market_eligibility(empty_assets, "NL")
        assert elig_empty["eligible_services"] == []

        zero_horizon = compute_flexibility_region({"assets": [], "horizon_steps": 0})
        assert zero_horizon["nominal_flex_up_kw"] == []
        assert zero_horizon["summary"]["nominal_peak_flex_up_kw"] == 0.0

        empty_settlement = settle_brp_imbalance_and_valuation(
            {
                "committed_schedule_kw": [],
                "actual_net_grid_kw": [],
                "capacity_payment_eur": 10.0,
            }
        )
        assert empty_settlement["horizon_steps"] == 0
        assert empty_settlement["total_imbalance_volume_kwh"] == 0.0
        assert empty_settlement["market_revenue_eur"] == pytest.approx(10.0)
        assert empty_settlement["avoided_cost_eur"] == 0.0
        assert empty_settlement["peak_demand_delta_pct"] == 0.0

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"horizon_steps": -1},
            {"horizon_steps": True},
            {"timestep_minutes": 0},
            {"timestep_minutes": -15},
            {"confidence_level": 0.49},
            {"confidence_level": 1.0},
            {"grid_export_limit_kw": -1.0},
            {"grid_import_limit_kw": -5.0},
            {"uncertainty_std_kw": -2.0},
            {"uncertainty_std_kw": float("nan")},
            {"baseline_net_grid_kw": [1.0, float("inf")]},
            {"horizon_steps": 4, "baseline_net_grid_kw": [1.0, 2.0]},
            {"assets": [{"asset_type": "UNKNOWN_DEVICE", "capacity_kw": 10.0}]},
            {"assets": [{"asset_type": "BESS", "capacity_kw": -10.0}]},
            {"assets": [{"asset_type": "BESS", "capacity_kw": 10.0, "soc": 1.5}]},
            {
                "assets": [
                    {
                        "asset_type": "BESS",
                        "capacity_kw": 10.0,
                        "min_soc": 0.8,
                        "max_soc": 0.2,
                    }
                ]
            },
            {
                "assets": [
                    {
                        "asset_type": "BESS",
                        "capacity_kw": 10.0,
                        "round_trip_efficiency": 1.2,
                    }
                ]
            },
        ],
    )
    def test_compute_flexibility_region_rejects_invalid_inputs(
        self, bad_payload: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError):
            compute_flexibility_region(bad_payload)

    def test_evaluate_market_eligibility_rejects_invalid_country_or_series(
        self,
    ) -> None:
        valid_region = compute_flexibility_region({"assets": [], "horizon_steps": 4})
        with pytest.raises(ValueError, match="Unsupported country"):
            evaluate_market_eligibility(valid_region, "FR")
        with pytest.raises(ValueError):
            evaluate_market_eligibility(valid_region, "")
        with pytest.raises(ValueError):
            evaluate_market_eligibility(
                {
                    "conservative_flex_up_kw": [10.0, 20.0],
                    "conservative_flex_down_kw": [10.0],
                },
                "NL",
            )

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"committed_schedule_kw": [1.0, 2.0], "actual_net_grid_kw": [1.0]},
            {
                "committed_schedule_kw": [1.0],
                "actual_net_grid_kw": [1.0],
                "baseline_net_grid_kw": [1.0, 2.0],
            },
            {
                "committed_schedule_kw": [float("nan")],
                "actual_net_grid_kw": [1.0],
            },
            {
                "committed_schedule_kw": [1.0],
                "actual_net_grid_kw": [1.0],
                "imbalance_price_eur_per_mwh": float("inf"),
            },
            {
                "committed_schedule_kw": [1.0],
                "actual_net_grid_kw": [1.0],
                "timestep_minutes": 0,
            },
            {
                "committed_schedule_kw": [1.0],
                "actual_net_grid_kw": [1.0],
                "settlement_mode": "invalid_mode",
            },
        ],
    )
    def test_settle_brp_imbalance_rejects_invalid_inputs(
        self, bad_payload: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError):
            settle_brp_imbalance_and_valuation(bad_payload)
