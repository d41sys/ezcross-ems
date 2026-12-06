"""Comprehensive hardening tests for core calculation modules (Issue #248).

Covers:
- backend/app/services/calculations/costs.py
- backend/app/services/calculations/risk.py
- backend/app/services/calculations/sensitivity.py
- backend/app/services/calculations/sizing.py
"""

from __future__ import annotations

import ast
import copy
import json
import math
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from app.services.calculations.costs import (
    CAPEX_EUR_PER_KW,
    LIFETIME_YEARS,
    OPEX_FRACTION,
    calc_annual_opex,
    calc_capex,
    calc_lcoe,
    calc_npv,
    calc_simple_payback,
)
from app.services.calculations.risk import calc_risk_score, scenario_risk_profile
from app.services.calculations.sensitivity import _tornado_span, sensitivity_analysis
from app.services.calculations.sizing import (
    recommend_battery,
    recommend_ev_chargers,
    recommend_heat_pump,
    recommend_solar_pv,
)

if TYPE_CHECKING:
    from app.services.config_service import CalculationConfig

_CALC_DIR = Path(__file__).resolve().parents[3] / "app" / "services" / "calculations"
_TARGET_MODULES = ("costs.py", "risk.py", "sensitivity.py", "sizing.py")

_NON_FINITE_AND_BOOL: tuple[Any, ...] = (
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    None,
    "100",
    10**400,
)


def _assert_no_negative_zero(obj: Any) -> None:
    """Recursively assert that no float in *obj* is -0.0 and all are finite."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float in output: {obj!r}"
        if obj == 0.0:
            assert math.copysign(1.0, obj) == 1.0, "Found -0.0 in output"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_negative_zero(k)
            _assert_no_negative_zero(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _assert_no_negative_zero(item)


def _assert_json_safe(obj: Any) -> None:
    """Assert strict JSON serialization without NaN/Inf and without -0.0."""
    _assert_no_negative_zero(obj)
    serialized = json.dumps(obj, allow_nan=False)
    assert isinstance(serialized, str)


# ---------------------------------------------------------------------------
# Module purity & static hygiene (AGENTS.md)
# ---------------------------------------------------------------------------


class TestModulePurity:
    """Verify all 4 core calculation modules stay 100% pure and free of bare sum()."""

    _FORBIDDEN_PREFIXES = (
        "sqlalchemy",
        "fastapi",
        "celery",
        "redis",
        "httpx",
        "requests",
        "os",
        "pathlib",
        "app.db",
        "app.models",
        "app.repositories",
        "app.api",
    )

    @pytest.mark.parametrize("filename", _TARGET_MODULES)
    def test_no_forbidden_runtime_imports(self, filename: str) -> None:
        source = (_CALC_DIR / filename).read_text(encoding="utf-8")
        tree = ast.parse(source)

        for node in tree.body:
            # Skip `if TYPE_CHECKING:` blocks
            if (
                isinstance(node, ast.If)
                and isinstance(node.test, ast.Name)
                and node.test.id == "TYPE_CHECKING"
            ):
                continue
            for sub in ast.walk(node):
                if isinstance(sub, ast.Import):
                    for alias in sub.names:
                        assert not alias.name.startswith(self._FORBIDDEN_PREFIXES), (
                            f"{filename} imports forbidden module {alias.name}"
                        )
                elif isinstance(sub, ast.ImportFrom) and sub.module:
                    assert not sub.module.startswith(self._FORBIDDEN_PREFIXES), (
                        f"{filename} imports from forbidden module {sub.module}"
                    )

    @pytest.mark.parametrize("filename", _TARGET_MODULES)
    def test_no_bare_sum_calls(self, filename: str) -> None:
        source = (_CALC_DIR / filename).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "sum", (
                    f"{filename} should use math.fsum instead of bare sum()"
                )


# ---------------------------------------------------------------------------
# costs.py hardening
# ---------------------------------------------------------------------------


class TestCostsHardening:
    def test_capex_and_opex_identities_and_aliases(self) -> None:
        for asset_type, rate in CAPEX_EUR_PER_KW.items():
            cap = 42.5
            capex = calc_capex(f"  {asset_type.upper()}  ", cap)
            assert capex == pytest.approx(rate * cap)
            opex = calc_annual_opex(asset_type, cap)
            assert opex == pytest.approx(capex * OPEX_FRACTION[asset_type])
            _assert_json_safe({"capex": capex, "opex": opex})

    def test_capex_and_opex_config_overrides_and_immutability(self) -> None:
        cfg: CalculationConfig = {
            "costs": {
                "capex_eur_per_kw": {"solar_pv": 1100.0},
                "opex_fraction": {"solar_pv": 0.025},
                "lifetime_years": {"solar_pv": 30},
                "discount_rate": 0.04,
            },
            "kpi": {"npv_horizon_years": 15},
        }
        snapshot = copy.deepcopy(cfg)

        assert calc_capex("solar_pv", 10.0, cfg) == pytest.approx(11_000.0)
        assert calc_annual_opex("solar_pv", 10.0, cfg) == pytest.approx(275.0)
        lcoe = calc_lcoe("solar_pv", 10.0, 10_000.0, config=cfg)
        pv = (1.0 - (1.0 + 0.04) ** -30) / 0.04
        assert lcoe == pytest.approx((11_000.0 + 275.0 * pv) / (10_000.0 * 30))

        npv = calc_npv(50_000.0, 12_000.0, 2_000.0, config=cfg)
        pv_npv = (1.0 - (1.0 + 0.04) ** -15) / 0.04
        assert npv == pytest.approx(10_000.0 * pv_npv - 50_000.0)

        assert cfg == snapshot

    def test_config_with_none_submappings_falls_back_cleanly(self) -> None:
        cfg_none = cast(
            "CalculationConfig",
            {"costs": None, "kpi": None},
        )
        assert calc_capex("solar_pv", 10.0, cfg_none) == pytest.approx(9_000.0)
        assert calc_annual_opex("solar_pv", 10.0, cfg_none) == pytest.approx(135.0)
        assert calc_lcoe("solar_pv", 10.0, 10_000.0, config=cfg_none) > 0.0
        assert calc_npv(10_000.0, 2_000.0, 500.0, config=cfg_none) > 0.0

        cfg_inner_none = cast(
            "CalculationConfig",
            {
                "costs": {
                    "capex_eur_per_kw": None,
                    "opex_fraction": None,
                    "lifetime_years": None,
                }
            },
        )
        assert calc_lcoe("solar_pv", 10.0, 10_000.0, config=cfg_inner_none) > 0.0

    def test_lcoe_and_npv_near_zero_and_huge_discount_rate_stability(self) -> None:
        # Near-zero discount rate must smoothly converge to dr == 0.0 without cancellation
        npv_zero = calc_npv(
            100_000.0, 15_000.0, 5_000.0, discount_rate=0.0, lifetime_years=20
        )
        npv_tiny = calc_npv(
            100_000.0, 15_000.0, 5_000.0, discount_rate=1e-15, lifetime_years=20
        )
        assert npv_tiny == pytest.approx(npv_zero, rel=1e-12)

        lcoe_zero = calc_lcoe("solar_pv", 100.0, 100_000.0, discount_rate=0.0)
        lcoe_tiny = calc_lcoe("solar_pv", 100.0, 100_000.0, discount_rate=1e-15)
        assert lcoe_tiny == pytest.approx(lcoe_zero, rel=1e-12)

        # Extreme high discount rate: PV factor -> 1 / dr without overflow
        npv_huge_r = calc_npv(
            100.0, 1_000.0, 0.0, discount_rate=1e300, lifetime_years=20
        )
        assert npv_huge_r == pytest.approx(-100.0)
        _assert_json_safe(npv_huge_r)

    def test_npv_fsum_cancellation_precision(self) -> None:
        # Three-term cancellation [1e16, -1.0, -1e16]: naive (rev - opex) - cap loses -1.0
        # because 1e16 - 1.0 rounds to 1e16 in float64, whereas math.fsum preserves -1.0.
        npv = calc_npv(
            capex=1e16,
            annual_revenue=1e16,
            annual_opex=1.0,
            discount_rate=0.0,
            lifetime_years=1,
        )
        assert npv == -1.0
        _assert_json_safe(npv)

    def test_float_integer_lifetime_accepted_and_non_integer_rejected(self) -> None:
        assert calc_npv(
            10_000.0, 2_000.0, 500.0, 0.0, cast(Any, 10.0)
        ) == pytest.approx(5_000.0)
        with pytest.raises(ValueError, match="lifetime_years"):
            calc_npv(10_000.0, 2_000.0, 500.0, 0.0, cast(Any, 10.5))

    def test_negative_zero_normalization_in_costs(self) -> None:
        _assert_json_safe(calc_capex("solar_pv", -0.0))
        _assert_json_safe(calc_annual_opex("solar_pv", -0.0))
        _assert_json_safe(calc_lcoe("solar_pv", -0.0, 1000.0))
        _assert_json_safe(calc_lcoe("solar_pv", 10.0, -0.0))
        _assert_json_safe(calc_npv(-0.0, -0.0, -0.0, -0.0, 10))
        _assert_json_safe(calc_simple_payback(-0.0, 100.0, 0.0))

    @pytest.mark.parametrize("bad", _NON_FINITE_AND_BOOL)
    def test_rejects_non_finite_and_bool_scalars(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            calc_capex("solar_pv", bad)
        with pytest.raises(ValueError):
            calc_annual_opex("solar_pv", bad)
        with pytest.raises(ValueError):
            calc_lcoe("solar_pv", bad, 1000.0)
        with pytest.raises(ValueError):
            calc_lcoe("solar_pv", 10.0, bad)
        with pytest.raises(ValueError):
            calc_lcoe("solar_pv", 10.0, 1000.0, discount_rate=bad)
        with pytest.raises(ValueError):
            calc_npv(bad, 1000.0, 100.0)
        with pytest.raises(ValueError):
            calc_npv(1000.0, bad, 100.0)
        with pytest.raises(ValueError):
            calc_npv(1000.0, 1000.0, bad)
        with pytest.raises(ValueError):
            calc_npv(1000.0, 1000.0, 100.0, discount_rate=bad)
        with pytest.raises(ValueError):
            calc_npv(1000.0, 1000.0, 100.0, lifetime_years=bad)
        with pytest.raises(ValueError):
            calc_simple_payback(bad, 1000.0, 100.0)
        with pytest.raises(ValueError):
            calc_simple_payback(1000.0, bad, 100.0)
        with pytest.raises(ValueError):
            calc_simple_payback(1000.0, 1000.0, bad)

    def test_rejects_physically_invalid_negatives_and_strings(self) -> None:
        for bad_asset in ("", "   ", None, 123, True):
            with pytest.raises(ValueError, match="asset_type"):
                calc_capex(cast(Any, bad_asset), 10.0)

        with pytest.raises(ValueError, match="capacity_kw"):
            calc_capex("solar_pv", -1.0)
        with pytest.raises(ValueError, match="capacity_kw"):
            calc_annual_opex("solar_pv", -0.01)
        with pytest.raises(ValueError, match="capacity_kw"):
            calc_lcoe("solar_pv", -1.0, 0.0)
        with pytest.raises(ValueError, match="discount_rate"):
            calc_lcoe("solar_pv", 10.0, 0.0, discount_rate=-0.05)
        with pytest.raises(ValueError, match="capex"):
            calc_npv(-1.0, 1000.0, 100.0)
        with pytest.raises(ValueError, match="annual_opex"):
            calc_npv(1000.0, 1000.0, -1.0)
        with pytest.raises(ValueError, match="discount_rate"):
            calc_npv(1000.0, 1000.0, 100.0, discount_rate=-0.01)
        with pytest.raises(ValueError, match="lifetime_years"):
            calc_npv(1000.0, 1000.0, 100.0, lifetime_years=0)
        with pytest.raises(ValueError, match="lifetime_years"):
            calc_npv(1000.0, 1000.0, 100.0, lifetime_years=-5)
        with pytest.raises(ValueError, match="capex"):
            calc_simple_payback(-1.0, 1000.0, 100.0)
        with pytest.raises(ValueError, match="annual_opex"):
            calc_simple_payback(1000.0, 1000.0, -1.0)

    def test_rejects_malformed_configs(self) -> None:
        with pytest.raises(ValueError, match="config"):
            calc_capex("solar_pv", 10.0, cast(Any, "bad"))
        with pytest.raises(ValueError, match=r"config\.costs"):
            calc_capex("solar_pv", 10.0, cast(Any, {"costs": "bad"}))
        with pytest.raises(ValueError, match=r"config\.costs\.capex_eur_per_kw"):
            calc_capex("solar_pv", 10.0, cast(Any, {"costs": {"capex_eur_per_kw": []}}))
        with pytest.raises(ValueError, match="capex_eur_per_kw"):
            calc_capex(
                "solar_pv", 10.0, {"costs": {"capex_eur_per_kw": {"solar_pv": -100}}}
            )
        with pytest.raises(ValueError, match="opex_fraction"):
            calc_annual_opex(
                "solar_pv", 10.0, {"costs": {"opex_fraction": {"solar_pv": -0.1}}}
            )
        with pytest.raises(ValueError, match="lifetime_years"):
            calc_lcoe(
                "solar_pv",
                10.0,
                1000.0,
                config={"costs": {"lifetime_years": {"solar_pv": 0}}},
            )
        with pytest.raises(ValueError, match="discount_rate"):
            calc_lcoe(
                "solar_pv",
                10.0,
                1000.0,
                config={"costs": {"discount_rate": float("nan")}},
            )
        with pytest.raises(ValueError, match=r"config\.costs\.discount_rate"):
            calc_npv(
                1000.0,
                500.0,
                100.0,
                config={"costs": {"discount_rate": -0.05}},
            )
        with pytest.raises(ValueError, match=r"config\.kpi\.npv_horizon_years"):
            calc_npv(
                1000.0,
                500.0,
                100.0,
                config={"kpi": {"npv_horizon_years": True}},
            )

    def test_overflow_guards_raise_value_error(self) -> None:
        with pytest.raises(ValueError, match="non-finite"):
            calc_capex("solar_pv", 1e307)
        with pytest.raises(ValueError, match="non-finite"):
            calc_annual_opex(
                "solar_pv",
                1e300,
                {
                    "costs": {
                        "capex_eur_per_kw": {"solar_pv": 1.0},
                        "opex_fraction": {"solar_pv": 1e20},
                    }
                },
            )
        with pytest.raises(ValueError, match="overflowed"):
            calc_lcoe(
                "solar_pv",
                1e308,
                1e10,
                discount_rate=0.0,
                config={
                    "costs": {
                        "capex_eur_per_kw": {"solar_pv": 1.0},
                        "opex_fraction": {"solar_pv": 1.0},
                        "lifetime_years": {"solar_pv": 1},
                    }
                },
            )
        with pytest.raises(ValueError, match="overflowed"):
            calc_npv(
                capex=1e308,
                annual_revenue=-1e308,
                annual_opex=1e308,
                discount_rate=0.0,
                lifetime_years=1,
            )
        with pytest.raises(ValueError, match="non-finite"):
            calc_npv(
                capex=0.0,
                annual_revenue=1e308,
                annual_opex=0.0,
                discount_rate=0.0,
                lifetime_years=10,
            )
        with pytest.raises(ValueError, match="overflowed"):
            calc_simple_payback(capex=100.0, annual_revenue=-1e308, annual_opex=1e308)
        with pytest.raises(ValueError, match="non-finite"):
            calc_simple_payback(capex=1e300, annual_revenue=1e-100, annual_opex=0.0)

    def test_simple_payback_negative_revenue_and_zero_capex(self) -> None:
        assert calc_simple_payback(0.0, 1000.0, 200.0) == 0.0
        assert calc_simple_payback(1000.0, -500.0, 100.0) == float("inf")
        assert LIFETIME_YEARS["solar_pv"] == 25


# ---------------------------------------------------------------------------
# risk.py hardening
# ---------------------------------------------------------------------------


class TestRiskHardening:
    def test_all_risk_level_boundaries(self) -> None:
        # aggregate = 0.0 -> low
        r_low = calc_risk_score(0.0, 1.0, 0.0, 0.0)
        assert r_low["risk_level"] == "low"
        # aggregate = 1.0 -> medium
        r_med = calc_risk_score(0.25, 0.75, 0.25, 0.25)
        assert r_med["aggregate"] == 1.0
        assert r_med["risk_level"] == "medium"
        # aggregate = 2.0 -> high
        r_high = calc_risk_score(0.5, 0.5, 0.5, 0.5)
        assert r_high["aggregate"] == 2.0
        assert r_high["risk_level"] == "high"
        # aggregate = 3.0 -> critical
        r_crit = calc_risk_score(0.75, 0.25, 0.75, 0.75)
        assert r_crit["aggregate"] == 3.0
        assert r_crit["risk_level"] == "critical"
        for res in (r_low, r_med, r_high, r_crit):
            _assert_json_safe(res)

    def test_negative_zero_normalization_in_risk(self) -> None:
        res = calc_risk_score(-0.0, 1.0, -0.0, -0.0)
        _assert_json_safe(res)

    def test_scenario_risk_profile_whitespace_case_and_unknown_fallbacks(self) -> None:
        res1 = scenario_risk_profile(
            "  BALANCED ", " DAY_AHEAD ", " nl ", solar_fraction=0.5
        )
        res2 = scenario_risk_profile("balanced", "day_ahead", "NL", solar_fraction=0.5)
        assert res1 == res2

        unknown = scenario_risk_profile(
            "custom_strat", "custom_market", "DE", solar_fraction=0.25
        )
        # Defaults: market=0.5 (2.0), avail=0.85 (0.6), weather=0.25 (1.0), reg=0.3 (1.2) -> agg=1.2
        assert unknown["market_volatility"] == 2.0
        assert unknown["asset_availability"] == 0.6
        assert unknown["weather_uncertainty"] == 1.0
        assert unknown["regulatory_risk"] == 1.2
        assert unknown["aggregate"] == 1.2
        assert unknown["risk_level"] == "medium"
        _assert_json_safe(unknown)

    @pytest.mark.parametrize("bad", (*_NON_FINITE_AND_BOOL, -0.0001, -1.0, 1.0001, 2.0))
    def test_rejects_invalid_unit_floats(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            calc_risk_score(bad, 0.5, 0.5, 0.5)
        with pytest.raises(ValueError):
            calc_risk_score(0.5, bad, 0.5, 0.5)
        with pytest.raises(ValueError):
            calc_risk_score(0.5, 0.5, bad, 0.5)
        with pytest.raises(ValueError):
            calc_risk_score(0.5, 0.5, 0.5, bad)
        with pytest.raises(ValueError):
            scenario_risk_profile("balanced", "day_ahead", "NL", solar_fraction=bad)

    @pytest.mark.parametrize("bad_str", ("", "   ", None, 42, True))
    def test_rejects_invalid_string_arguments(self, bad_str: Any) -> None:
        with pytest.raises(ValueError, match="strategy"):
            scenario_risk_profile(bad_str, "day_ahead", "NL")
        with pytest.raises(ValueError, match="market_service_type"):
            scenario_risk_profile("balanced", bad_str, "NL")
        with pytest.raises(ValueError, match="country"):
            scenario_risk_profile("balanced", "day_ahead", bad_str)


# ---------------------------------------------------------------------------
# sensitivity.py hardening
# ---------------------------------------------------------------------------


class TestSensitivityHardening:
    def test_monotonicity_zero_discount_rate_and_tornado_discount_span(self) -> None:
        res = sensitivity_analysis(
            base_capex=100_000.0,
            base_annual_revenue=25_000.0,
            base_annual_opex=5_000.0,
            discount_rate=0.05,
            lifetime_years=20,
        )
        _assert_json_safe(res)
        series = cast(dict[str, list[dict[str, float]]], res["series"])
        tornado = cast(list[dict[str, Any]], res["tornado"])

        # Energy price NPV increases monotonically with variation
        ep_npvs = [p["npv_eur"] for p in series["energy_price"]]
        assert ep_npvs == sorted(ep_npvs)
        assert ep_npvs[0] < ep_npvs[-1]

        # CAPEX NPV decreases monotonically with variation
        capex_npvs = [p["npv_eur"] for p in series["capex"]]
        assert capex_npvs == sorted(capex_npvs, reverse=True)
        assert capex_npvs[0] > capex_npvs[-1]

        # Discount rate NPV decreases monotonically with rate delta (positive cashflow)
        dr_npvs = [p["npv_eur"] for p in series["discount_rate"]]
        assert dr_npvs == sorted(dr_npvs, reverse=True)
        assert dr_npvs[0] > dr_npvs[-1]

        # Discount rate tornado entry captures real +/-2 pp endpoints, not 0 span
        dr_tornado = next(t for t in tornado if t["parameter"] == "discount_rate")
        assert dr_tornado["low_npv"] == dr_npvs[0]
        assert dr_tornado["high_npv"] == dr_npvs[-1]
        assert dr_tornado["low_npv"] != dr_tornado["high_npv"]

        # Zero discount rate: 0% delta point matches base_npv exactly
        res_zero_dr = sensitivity_analysis(
            base_capex=50_000.0,
            base_annual_revenue=10_000.0,
            base_annual_opex=2_000.0,
            discount_rate=0.0,
            lifetime_years=10,
        )
        _assert_json_safe(res_zero_dr)
        zero_series = cast(dict[str, list[dict[str, float]]], res_zero_dr["series"])
        zero_dr_point = next(
            p for p in zero_series["discount_rate"] if p["variation_pct"] == 0.0
        )
        assert zero_dr_point["npv_eur"] == res_zero_dr["base_npv"]

    def test_negative_zero_rounding_normalized(self) -> None:
        # base_npv = (0.0 - 0.1) * 1 - 0.0 = -0.1 -> round(-0.1, 0) is -0.0 without normalization
        res = sensitivity_analysis(
            base_capex=0.0,
            base_annual_revenue=0.0,
            base_annual_opex=0.1,
            discount_rate=0.0,
            lifetime_years=1,
        )
        _assert_json_safe(res)
        assert res["base_npv"] == 0.0

    def test_float_integer_lifetime_accepted(self) -> None:
        res = sensitivity_analysis(10_000.0, 2_000.0, 500.0, 0.05, cast(Any, 10.0))
        _assert_json_safe(res)

    @pytest.mark.parametrize("bad", _NON_FINITE_AND_BOOL)
    def test_rejects_non_finite_and_bool(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            sensitivity_analysis(bad, 20_000.0, 5_000.0)
        with pytest.raises(ValueError):
            sensitivity_analysis(100_000.0, bad, 5_000.0)
        with pytest.raises(ValueError):
            sensitivity_analysis(100_000.0, 20_000.0, bad)
        with pytest.raises(ValueError):
            sensitivity_analysis(100_000.0, 20_000.0, 5_000.0, discount_rate=bad)
        with pytest.raises(ValueError):
            sensitivity_analysis(100_000.0, 20_000.0, 5_000.0, lifetime_years=bad)

    def test_rejects_invalid_domains_and_overflows(self) -> None:
        with pytest.raises(ValueError, match="base_capex"):
            sensitivity_analysis(-1.0, 20_000.0, 5_000.0)
        with pytest.raises(ValueError, match="base_annual_opex"):
            sensitivity_analysis(100_000.0, 20_000.0, -1.0)
        with pytest.raises(ValueError, match="discount_rate"):
            sensitivity_analysis(100_000.0, 20_000.0, 5_000.0, discount_rate=-0.01)
        with pytest.raises(ValueError, match="lifetime_years"):
            sensitivity_analysis(100_000.0, 20_000.0, 5_000.0, lifetime_years=0)
        with pytest.raises(ValueError, match="lifetime_years"):
            sensitivity_analysis(
                100_000.0, 20_000.0, 5_000.0, lifetime_years=cast(Any, 5.5)
            )
        with pytest.raises(ValueError, match="overflowed"):
            sensitivity_analysis(
                1.5e308, 100.0, 10.0, discount_rate=0.0, lifetime_years=1
            )
        with pytest.raises(ValueError, match="overflowed"):
            sensitivity_analysis(
                100.0, 1.5e308, 10.0, discount_rate=0.0, lifetime_years=1
            )
        with pytest.raises(ValueError, match="tornado NPV span overflowed"):
            _tornado_span(
                {
                    "parameter": "energy_price",
                    "low_npv": -1e308,
                    "high_npv": 1e308,
                    "base_npv": 0.0,
                }
            )


# ---------------------------------------------------------------------------
# sizing.py hardening
# ---------------------------------------------------------------------------


class TestSizingHardening:
    def test_solar_pv_config_overrides_immutability_and_zero_roof(self) -> None:
        cfg: CalculationConfig = {
            "sizing": {
                "solar_yield_kwh_kwp": 1000.0,
                "roof_density_kwp_m2": 0.2,
            }
        }
        snapshot = copy.deepcopy(cfg)
        # 50_000 * 0.8 / 1000 = 40 kWp; roof cap = 100 * 0.2 = 20 kWp -> 20.0
        assert recommend_solar_pv(50_000.0, roof_area_m2=100.0, config=cfg) == 20.0
        # Large roof -> demand limited: 40.0
        assert recommend_solar_pv(50_000.0, roof_area_m2=500.0, config=cfg) == 40.0
        # Zero roof area -> 0.0
        assert recommend_solar_pv(50_000.0, roof_area_m2=0.0, config=cfg) == 0.0
        assert cfg == snapshot

        # None sizing sub-dict falls back cleanly
        cfg_none = cast("CalculationConfig", {"sizing": None})
        assert recommend_solar_pv(10_000.0, roof_area_m2=500.0, config=cfg_none) == 8.4

    def test_ev_chargers_all_building_types_and_zero_area(self) -> None:
        assert recommend_ev_chargers(600.0, "  OFFICE ") == 6
        assert recommend_ev_chargers(600.0, "Retail") == 3
        assert recommend_ev_chargers(800.0, "RESIDENTIAL") == 10
        assert recommend_ev_chargers(900.0, "industrial") == 3
        assert recommend_ev_chargers(0.0, "office") == 1

    def test_negative_zero_normalization_in_sizing(self) -> None:
        _assert_json_safe(recommend_solar_pv(-0.0, -0.0))
        _assert_json_safe(recommend_battery(-0.0, -0.0))
        _assert_json_safe(recommend_heat_pump(-0.0))

    @pytest.mark.parametrize("bad", _NON_FINITE_AND_BOOL)
    def test_rejects_non_finite_and_bool(self, bad: Any) -> None:
        with pytest.raises(ValueError):
            recommend_solar_pv(bad, 200.0)
        with pytest.raises(ValueError):
            recommend_solar_pv(10_000.0, bad)
        with pytest.raises(ValueError):
            recommend_battery(bad, 10.0)
        with pytest.raises(ValueError):
            recommend_battery(10.0, bad)
        with pytest.raises(ValueError):
            recommend_heat_pump(bad)
        with pytest.raises(ValueError):
            recommend_ev_chargers(bad, "office")

    def test_rejects_invalid_domains_configs_and_overflows(self) -> None:
        # Invalid roof_area_m2 rejected even when demand <= 0
        with pytest.raises(ValueError, match="roof_area_m2"):
            recommend_solar_pv(-100.0, roof_area_m2=-10.0)
        with pytest.raises(ValueError, match="config"):
            recommend_solar_pv(10_000.0, config=cast(Any, "bad"))
        with pytest.raises(ValueError, match=r"config\.sizing"):
            recommend_solar_pv(10_000.0, config=cast(Any, {"sizing": []}))
        with pytest.raises(ValueError, match="solar_yield_kwh_kwp"):
            recommend_solar_pv(
                10_000.0, config={"sizing": {"solar_yield_kwh_kwp": 0.0}}
            )
        with pytest.raises(ValueError, match="solar_yield_kwh_kwp"):
            recommend_solar_pv(
                10_000.0, config={"sizing": {"solar_yield_kwh_kwp": -500.0}}
            )
        with pytest.raises(ValueError, match="roof_density_kwp_m2"):
            recommend_solar_pv(
                10_000.0, config={"sizing": {"roof_density_kwp_m2": 0.0}}
            )
        with pytest.raises(ValueError, match="roof_density_kwp_m2"):
            recommend_solar_pv(
                10_000.0, config={"sizing": {"roof_density_kwp_m2": -0.1}}
            )

        # Battery negatives and overflow
        with pytest.raises(ValueError, match="peak_demand_kw"):
            recommend_battery(-1.0, 10.0)
        with pytest.raises(ValueError, match="solar_capacity_kwp"):
            recommend_battery(10.0, -1.0)
        with pytest.raises(ValueError, match="non-finite"):
            recommend_battery(1e308, 0.0)

        # Solar PV overflow
        with pytest.raises(ValueError, match="non-finite"):
            recommend_solar_pv(
                1e308,
                roof_area_m2=100.0,
                config={"sizing": {"solar_yield_kwh_kwp": 1e-10}},
            )
        with pytest.raises(ValueError, match="non-finite"):
            recommend_solar_pv(
                10_000.0,
                roof_area_m2=1e308,
                config={"sizing": {"roof_density_kwp_m2": 10.0}},
            )

        # Heat pump & EV invalid building_type / negative floor area
        for bad_bt in ("", "   ", None, 123, False):
            with pytest.raises(ValueError, match="building_type"):
                recommend_heat_pump(10.0, building_type=cast(Any, bad_bt))
            with pytest.raises(ValueError, match="building_type"):
                recommend_ev_chargers(100.0, building_type=cast(Any, bad_bt))
        with pytest.raises(ValueError, match="floor_area_m2"):
            recommend_ev_chargers(-10.0, "office")


# ---------------------------------------------------------------------------
# Randomized fuzz invariants (deterministic seed)
# ---------------------------------------------------------------------------


class TestRandomizedFuzzInvariants:
    def test_fuzz_valid_inputs_preserve_invariants_and_json_safety(self) -> None:
        rng = random.Random(248)
        asset_types = list(CAPEX_EUR_PER_KW.keys()) + ["unknown_asset"]
        strategies = [
            "conservative",
            "balanced",
            "aggressive",
            "self_consumption",
            "other",
        ]
        markets = ["fcr", "day_ahead", "imbalance", "balancing", "other"]
        countries = ["NL", "SE", "BE", "DE"]
        buildings = ["office", "retail", "residential", "industrial", "hospital"]

        for _ in range(100):
            asset = rng.choice(asset_types)
            cap = rng.uniform(0.0, 50_000.0)
            energy = rng.uniform(0.0, 1e8)
            dr = rng.uniform(0.0, 0.25)
            lt = rng.randint(1, 50)

            capex = calc_capex(asset, cap)
            opex = calc_annual_opex(asset, cap)
            lcoe = calc_lcoe(asset, cap, energy, discount_rate=dr)
            rev = rng.uniform(-1e5, 1e6)
            npv = calc_npv(capex, rev, opex, discount_rate=dr, lifetime_years=lt)
            pb = calc_simple_payback(capex, rev, opex)

            assert capex >= 0.0
            assert opex >= 0.0
            assert lcoe >= 0.0
            _assert_json_safe({"capex": capex, "opex": opex, "lcoe": lcoe, "npv": npv})
            if rev > opex:
                assert math.isfinite(pb) and pb >= 0.0
            else:
                assert math.isinf(pb) and pb > 0.0

            # Risk invariants
            mv, aa, wu, rr = (rng.uniform(0.0, 1.0) for _ in range(4))
            risk = calc_risk_score(mv, aa, wu, rr)
            _assert_json_safe(risk)
            for key in (
                "market_volatility",
                "asset_availability",
                "weather_uncertainty",
                "regulatory_risk",
                "aggregate",
            ):
                val = cast(float, risk[key])
                assert 0.0 <= val <= 4.0
            assert risk["risk_level"] in {"low", "medium", "high", "critical"}

            profile = scenario_risk_profile(
                rng.choice(strategies),
                rng.choice(markets),
                rng.choice(countries),
                solar_fraction=rng.uniform(0.0, 1.0),
            )
            _assert_json_safe(profile)

            # Sensitivity invariants
            sens = sensitivity_analysis(
                capex, max(0.0, rev), opex, discount_rate=dr, lifetime_years=lt
            )
            _assert_json_safe(sens)
            tornado = cast(list[dict[str, Any]], sens["tornado"])
            spans = [
                abs(math.fsum([float(t["high_npv"]), -float(t["low_npv"])]))
                for t in tornado
            ]
            assert spans == sorted(spans, reverse=True)

            # Sizing invariants
            roof = rng.uniform(0.0, 10_000.0)
            pv = recommend_solar_pv(energy, roof_area_m2=roof)
            bat = recommend_battery(cap, pv)
            hp = recommend_heat_pump(rng.uniform(-50.0, 1000.0), rng.choice(buildings))
            ev = recommend_ev_chargers(
                rng.uniform(0.0, 50_000.0), rng.choice(buildings)
            )
            assert 0.0 <= pv <= round(roof * 0.15, 1) + 0.1
            assert bat >= 0.0
            assert hp >= 0.0
            assert isinstance(ev, int) and ev >= 1
            _assert_json_safe({"pv": pv, "bat": bat, "hp": hp, "ev": ev})
