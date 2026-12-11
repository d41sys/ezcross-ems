"""Hardening unit tests for core backend services (Issue #343).

Covers:
  - app.services.scenario
  - app.services.demand_profiles
  - app.services.sizing_service
  - app.services.reference_search_service
  - app.services.engine_registry
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

# Ensure Settings() can be imported when running standalone with --noconftest
# and no .env file (uses credential-free placeholders; no DB is contacted).
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://localhost:5432/unit_test_db"
)
os.environ.setdefault("SECRET_KEY", "u" * 32)

from app.models.enums import AssetType, BuildingType, Country  # noqa: E402
from app.repositories import reference_repository, workspace_repository  # noqa: E402
from app.schemas.library import ReferenceSearchRequest  # noqa: E402
from app.services import (  # noqa: E402
    demand_profiles,
    engine_registry,
    library_service,
    reference_search_service,
    scenario,
    sizing_service,
)
from app.services.config_service import ConfigService  # noqa: E402
from app.services.engine_registry import (  # noqa: E402
    AlgorithmInfo,
    EngineInfo,
    get_algorithm,
    get_engine,
    list_algorithms,
    list_engines,
)
from app.services.reference_search_service import (  # noqa: E402
    escape_ilike,
    search_reference_metadata,
    search_references,
)
from app.services.scenario import (  # noqa: E402
    CO2_FACTORS,
    ENERGY_PRICED,
    HOURS_ACTIVE,
    compute_scenario_kpis,
)
from app.services.sizing_service import (  # noqa: E402
    NoBuildingsError,
    build_sizing_recommendations,
    recommend_environment_sizing,
)

# ---------------------------------------------------------------------------
# Helpers (no hardcoded secrets, no DB connections)
# ---------------------------------------------------------------------------


def _flex_hours(up: float = 20.0, down: float = 10.0) -> list[dict[str, float]]:
    return [{"hour": h, "flex_up_kw": up, "flex_down_kw": down} for h in range(24)]


def _asset(asset_type: Any = "SOLAR_PV", capacity_kw: Any = 50.0) -> SimpleNamespace:
    return SimpleNamespace(asset_type=asset_type, capacity_kw=capacity_kw)


def _market(
    service_type: Any = "DAY_AHEAD",
    price_range_eur: Any = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        service_type=service_type,
        price_range_eur=price_range_eur,
    )


def _building(**overrides: Any) -> Any:
    defaults: dict[str, Any] = {
        "building_type": BuildingType.OFFICE,
        "floor_area_m2": 1000.0,
        "num_floors": 2,
        "construction_year": 2005,
        "heating_demand_kwh_m2_yr": None,
        "electricity_demand_kwh_m2_yr": None,
        "environment_id": 1,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _temps(value: float = 10.0, count: int = 8760) -> list[float]:
    return [value] * count


def _make_ragkit_module(search_fn: Any) -> ModuleType:
    mod = ModuleType("ragkit")
    setattr(mod, "search", search_fn)
    return mod


# ===========================================================================
# 1. app.services.scenario
# ===========================================================================


class TestScenarioHardening:
    def test_constants_are_immutable(self) -> None:
        with pytest.raises(TypeError):
            cast(Any, HOURS_ACTIVE)["DAY_AHEAD"] = 1
        with pytest.raises(TypeError):
            cast(Any, CO2_FACTORS)["NL"] = 99.0
        assert isinstance(ENERGY_PRICED, frozenset)

    def test_solar_gen_kw_bounds_and_validation(self) -> None:
        assert scenario._solar_gen_kw(100.0, 0) == 0.0
        assert scenario._solar_gen_kw(100.0, 19) == 0.0
        assert scenario._solar_gen_kw(100.0, 13) > 0.0
        assert scenario._solar_gen_kw(0.0, 12) == 0.0

        for bad_hour in (-1, 24, True, False, 12.5, "12"):
            with pytest.raises(ValueError, match="hour"):
                scenario._solar_gen_kw(10.0, cast(Any, bad_hour))

        for bad_cap in (-1.0, float("nan"), float("inf"), True, "10"):
            with pytest.raises(ValueError, match="capacity_kw"):
                scenario._solar_gen_kw(cast(Any, bad_cap), 12)

    def test_get_price_zero_not_overridden_and_validation(self) -> None:
        # Regression: explicit 0.0 price must NOT fall back to "avg"
        m_zero = _market(price_range_eur={"low": 0.0, "avg": 80.0})
        assert scenario._get_price(m_zero, "low") == 0.0

        # Missing or None key falls back to avg; missing both returns 0.0
        m_fallback = _market(price_range_eur={"low": None, "avg": 65.5})
        assert scenario._get_price(m_fallback, "low") == 65.5
        assert scenario._get_price(_market(price_range_eur={}), "low") == 0.0
        assert scenario._get_price(_market(price_range_eur=None), "avg") == 0.0

        with pytest.raises(ValueError, match="market must not be None"):
            scenario._get_price(None, "avg")
        with pytest.raises(ValueError, match="mapping"):
            scenario._get_price(_market(price_range_eur=[10.0]), "avg")
        with pytest.raises(ValueError, match="control characters"):
            scenario._get_price(m_zero, "avg\x00")

        for bad_price in (-5.0, float("nan"), float("inf"), True, "100"):
            with pytest.raises(ValueError, match="market price"):
                scenario._get_price(_market(price_range_eur={"avg": bad_price}), "avg")

    def test_self_consumption_happy_path_and_empty_inputs(self) -> None:
        res_nl = compute_scenario_kpis(
            _flex_hours(down=15.0),
            [_asset("AssetType.SOLAR_PV", 60.0), _asset("BATTERY", 40.0)],
            [],
            "SELF_CONSUMPTION",
            {},
            "nl",
        )
        assert res_nl["annual_revenue_eur"] == 0.0
        assert 0.0 <= res_nl["self_consumption_rate"] <= 100.0
        assert 0.0 <= res_nl["peak_reduction_pct"] <= 25.0
        assert res_nl["co2_reduction_kg"] > 0.0
        assert res_nl["risk_score"] == 0.0

        res_se = compute_scenario_kpis(
            _flex_hours(down=15.0),
            [_asset("SOLAR_PV", 60.0)],
            [],
            "SELF_CONSUMPTION",
            {},
            "SE",
        )
        assert res_se["co2_reduction_kg"] < res_nl["co2_reduction_kg"]

        res_empty = compute_scenario_kpis([], [], [], "SELF_CONSUMPTION", {}, "DE")
        assert res_empty["self_consumption_rate"] == 0.0
        assert res_empty["peak_reduction_pct"] == 0.0
        assert res_empty["co2_reduction_kg"] == 0.0

    def test_market_maximizer_and_balanced_happy_paths_no_mutation(self) -> None:
        markets = [
            _market("MarketServiceType.DAY_AHEAD", {"avg": 80.0, "high": 120.0}),
            _market("BALANCING", {"avg": 50.0, "high": 90.0}),
            _market("CUSTOM_MARKET", {"avg": 10.0}),
        ]
        params: dict[str, Any] = {
            "price_assumption": "high",
            "self_consumption_weight": 0.6,
            "market_weight": 0.4,
        }
        params_before = dict(params)
        hours = _flex_hours(up=30.0, down=12.0)

        mm = compute_scenario_kpis(hours, [], markets, "MARKET_MAXIMIZER", params, "BE")
        assert mm["annual_revenue_eur"] > 0.0
        assert mm["risk_score"] == 0.8

        bal = compute_scenario_kpis(
            hours,
            [_asset("SOLAR_PV", 40.0)],
            markets,
            "BALANCED",
            params,
            "NL",
        )
        assert bal["annual_revenue_eur"] == round(
            mm["annual_revenue_eur"] * 0.4 * 0.5, 4
        )
        assert bal["risk_score"] == round(0.8 * 0.4, 4)
        assert params == params_before

    def test_scenario_validation_and_overflow_guards(self) -> None:
        hours = _flex_hours()
        assets = [_asset()]
        markets = [_market("DAY_AHEAD", {"avg": 50.0})]

        with pytest.raises(ValueError, match="Unknown strategy"):
            compute_scenario_kpis(hours, assets, markets, "INVALID", {}, "NL")
        for bad_str in ("", "   ", "NL\x00", "NL\n", 123, "a" * 129):
            with pytest.raises(ValueError):
                compute_scenario_kpis(
                    hours, assets, markets, "SELF_CONSUMPTION", {}, cast(Any, bad_str)
                )

        with pytest.raises(ValueError, match="parameters"):
            compute_scenario_kpis(
                hours, assets, markets, "SELF_CONSUMPTION", cast(Any, None), "NL"
            )
        with pytest.raises(ValueError, match="parameters"):
            scenario._compute_market_maximizer(hours, markets, cast(Any, ["bad"]), "NL")

        for bad_seq in ("abc", b"abc", 42, None):
            with pytest.raises(ValueError):
                compute_scenario_kpis(
                    cast(Any, bad_seq), assets, markets, "SELF_CONSUMPTION", {}, "NL"
                )

        with pytest.raises(ValueError, match="mapping"):
            compute_scenario_kpis(
                cast(Any, ["bad"]), assets, markets, "SELF_CONSUMPTION", {}, "NL"
            )
        with pytest.raises(ValueError, match="missing"):
            compute_scenario_kpis(
                [{"hour": 0}], assets, markets, "SELF_CONSUMPTION", {}, "NL"
            )
        with pytest.raises(ValueError, match="finite"):
            compute_scenario_kpis(
                [{"flex_down_kw": float("nan")}],
                assets,
                markets,
                "SELF_CONSUMPTION",
                {},
                "NL",
            )

        with pytest.raises(ValueError, match="assets\\[0\\]"):
            compute_scenario_kpis(hours, [None], [], "SELF_CONSUMPTION", {}, "NL")
        with pytest.raises(ValueError, match="asset_type"):
            compute_scenario_kpis(
                hours, [_asset(asset_type=None)], [], "SELF_CONSUMPTION", {}, "NL"
            )
        with pytest.raises(ValueError, match="eligible_markets\\[0\\]"):
            compute_scenario_kpis(hours, [], [None], "MARKET_MAXIMIZER", {}, "NL")
        with pytest.raises(ValueError, match="service_type"):
            compute_scenario_kpis(
                hours,
                [],
                [_market(service_type=None)],
                "MARKET_MAXIMIZER",
                {},
                "NL",
            )

        for bad_weights in (
            {"self_consumption_weight": -0.1, "market_weight": 0.5},
            {"self_consumption_weight": 1.1, "market_weight": 0.0},
            {"self_consumption_weight": 0.7, "market_weight": 0.7},
            {"self_consumption_weight": float("nan"), "market_weight": 0.2},
            {"self_consumption_weight": True, "market_weight": 0.0},
        ):
            with pytest.raises(ValueError):
                compute_scenario_kpis(
                    hours, assets, markets, "BALANCED", bad_weights, "NL"
                )

        with pytest.raises(ValueError, match="overflowed"):
            compute_scenario_kpis(
                hours,
                [_asset("SOLAR_PV", 1e308), _asset("SOLAR_PV", 1e308)],
                [],
                "SELF_CONSUMPTION",
                {},
                "NL",
            )


# ===========================================================================
# 2. app.services.demand_profiles
# ===========================================================================


class TestDemandProfilesHardening:
    @pytest.mark.parametrize(
        ("year", "btype", "expected_heating_m2"),
        [
            (1960, BuildingType.OFFICE, 180.0 * 1.2),
            (1985, "school", 120.0 * 0.9),
            (2000, "HOTEL", 80.0 * 1.1),
            (2020, "RETAIL", 40.0 * 0.8),
            (None, "RESIDENTIAL", 80.0 * 1.0),
        ],
    )
    def test_generate_demand_profiles_all_buckets_and_types(
        self, year: int | None, btype: Any, expected_heating_m2: float
    ) -> None:
        b = _building(
            building_type=btype,
            floor_area_m2=500.0,
            construction_year=year,
        )
        profiles = demand_profiles.generate_demand_profiles(b)
        assert len(profiles) == 2
        heating, elec = profiles
        assert heating["demand_type"] == "SPACE_HEATING"
        assert elec["demand_type"] == "ELECTRICITY"
        assert len(heating["values"]) == 24
        assert len(elec["values"]) == 24
        assert heating["annual_kwh"] == pytest.approx(expected_heating_m2 * 500.0)
        assert heating["peak_kw"] == pytest.approx(heating["annual_kwh"] / 2000.0)
        assert all(math.isfinite(v) and v >= 0.0 for v in heating["values"])
        assert all(math.isfinite(v) and v >= 0.0 for v in elec["values"])

        # Caller mutation isolation
        heating["values"][0] = 999999.0
        again = demand_profiles.generate_demand_profiles(b)
        assert again[0]["values"][0] == 0.0

    def test_explicit_demands_including_zero(self) -> None:
        b = _building(
            floor_area_m2=200.0,
            heating_demand_kwh_m2_yr=0.0,
            electricity_demand_kwh_m2_yr=25.0,
        )
        heating, elec = demand_profiles.generate_demand_profiles(b)
        assert heating["annual_kwh"] == 0.0
        assert heating["peak_kw"] == 0.0
        assert all(v == 0.0 for v in heating["values"])
        assert elec["annual_kwh"] == pytest.approx(5000.0)

    def test_demand_profiles_validation_and_edge_cases(self) -> None:
        with pytest.raises(ValueError, match="building must not be None"):
            demand_profiles.generate_demand_profiles(cast(Any, None))

        for bad_area in (None, 0, -50.0, float("nan"), float("inf"), True, "100"):
            with pytest.raises(ValueError, match="floor_area_m2"):
                demand_profiles.generate_demand_profiles(
                    _building(floor_area_m2=bad_area)
                )

        for bad_type in (None, "", "   ", "OFFICE\x00", "OFFICE\n", 42):
            with pytest.raises(ValueError, match="building_type"):
                demand_profiles.generate_demand_profiles(
                    _building(building_type=bad_type)
                )

        # Regression: construction_year=0 or True must NOT silently fall back
        for bad_year in (0, True, False, 1799, 2101, 2000.5, "2000"):
            with pytest.raises(ValueError, match="construction_year"):
                demand_profiles.generate_demand_profiles(
                    _building(construction_year=bad_year)
                )

        for bad_val in (-1.0, float("nan"), float("inf"), True, "50"):
            with pytest.raises(ValueError, match="heating_demand_kwh_m2_yr"):
                demand_profiles.generate_demand_profiles(
                    _building(heating_demand_kwh_m2_yr=bad_val)
                )
            with pytest.raises(ValueError, match="electricity_demand_kwh_m2_yr"):
                demand_profiles.generate_demand_profiles(
                    _building(electricity_demand_kwh_m2_yr=bad_val)
                )

        with pytest.raises(ValueError, match="overflowed"):
            demand_profiles.generate_demand_profiles(
                _building(floor_area_m2=1e308, heating_demand_kwh_m2_yr=100.0)
            )
        with pytest.raises(ValueError, match="overflowed"):
            demand_profiles.generate_demand_profiles(
                _building(
                    floor_area_m2=1e308,
                    heating_demand_kwh_m2_yr=0.0,
                    electricity_demand_kwh_m2_yr=100.0,
                )
            )

        with pytest.raises(ValueError, match="empty"):
            demand_profiles._scale_shape([], 10.0)
        with pytest.raises(ValueError, match="positive"):
            demand_profiles._scale_shape([0.0, 0.0], 10.0)
        with pytest.raises(ValueError, match="peak_kw"):
            demand_profiles._scale_shape([1.0], float("inf"))


# ===========================================================================
# 3. app.services.sizing_service
# ===========================================================================


class TestSizingServiceHardening:
    def test_scaled_and_add_into_guards(self) -> None:
        original = [1.0, 3.0]
        unscaled = sizing_service._scaled(original, None)
        assert unscaled == [1.0, 3.0]
        unscaled[0] = 999.0
        assert original[0] == 1.0  # no aliasing

        assert sizing_service._scaled([1.0, 3.0], 0.0) == [0.0, 0.0]
        assert sizing_service._scaled([0.0, 0.0], 100.0) == [0.0, 0.0]
        assert sizing_service._scaled([1.0, 3.0], 40.0) == [10.0, 30.0]

        with pytest.raises(ValueError, match="sequence"):
            sizing_service._scaled(cast(Any, "bad"), 10.0)
        with pytest.raises(ValueError, match="negative"):
            sizing_service._scaled([-1.0, 2.0], 10.0)
        with pytest.raises(ValueError, match="finite"):
            sizing_service._scaled([float("nan")], 10.0)
        with pytest.raises(ValueError, match="overflowed"):
            sizing_service._scaled([1e308, 1e308], 10.0)
        with pytest.raises(ValueError, match="overflowed"):
            sizing_service._scaled([1e-300, 1e-300], 1e308)

        acc = [1.0, 2.0]
        sizing_service._add_into(acc, [3.0, 4.0])
        assert acc == [4.0, 6.0]
        with pytest.raises(ValueError, match="mismatch"):
            sizing_service._add_into(acc, [1.0])
        with pytest.raises(ValueError, match="overflowed"):
            sizing_service._add_into([1e308], [1e308])

    def test_build_sizing_recommendations_happy_and_zero_demand(self) -> None:
        b1 = _building(
            building_type=BuildingType.OFFICE,
            floor_area_m2=2000.0,
            num_floors=4,
            electricity_demand_kwh_m2_yr=50.0,
            heating_demand_kwh_m2_yr=80.0,
        )
        b2 = _building(
            building_type="RESIDENTIAL",
            floor_area_m2=500.0,
            num_floors=None,
        )
        cfg: Any = {
            "sizing": {"solar_yield_kwh_kwp": 950.0, "roof_density_kwp_m2": 0.15},
            "electricity": {"base_demand_w_m2": {"OFFICE": 20.0}},
            "heating": {"specific_loss": {"OFFICE": 1.8}, "t_set_default": 20.0},
        }
        recs = build_sizing_recommendations(
            [b1, b2],
            country=Country.NL,
            hourly_temperatures=_temps(5.0),
            config=cfg,
        )
        by_type = {r.asset_type: r for r in recs}
        assert set(by_type) == {
            AssetType.SOLAR_PV,
            AssetType.BATTERY,
            AssetType.HEAT_PUMP,
            AssetType.EV_CHARGER,
        }
        assert all(
            math.isfinite(r.recommended_capacity_kw) and r.recommended_capacity_kw > 0
            for r in recs
        )

        # Zero electricity & heating demand -> only EV_CHARGER recommended
        zero_b = _building(
            floor_area_m2=200.0,
            electricity_demand_kwh_m2_yr=0.0,
            heating_demand_kwh_m2_yr=0.0,
        )
        recs_zero = build_sizing_recommendations(
            [zero_b],
            country="NL",
            hourly_temperatures=_temps(25.0),
        )
        assert [r.asset_type for r in recs_zero] == [AssetType.EV_CHARGER]

    def test_build_sizing_recommendations_rejects_bad_inputs_and_configs(self) -> None:
        with pytest.raises(NoBuildingsError):
            build_sizing_recommendations([], country="NL", hourly_temperatures=_temps())
        with pytest.raises(ValueError, match="sequence"):
            build_sizing_recommendations(
                cast(Any, "not-a-list"), country="NL", hourly_temperatures=_temps()
            )
        with pytest.raises(ValueError, match="None"):
            build_sizing_recommendations(
                cast(Any, [None]), country="NL", hourly_temperatures=_temps()
            )

        valid_b: list[Any] = [_building()]
        for bad_country in ("", "   ", "NL\x00", 123):
            with pytest.raises(ValueError, match="country"):
                build_sizing_recommendations(
                    valid_b,
                    country=cast(Any, bad_country),
                    hourly_temperatures=_temps(),
                )
        for bad_temps in (
            "abc",
            [],
            _temps(10.0, count=24),
            [float("nan")] * 8760,
            [True] * 8760,
        ):
            with pytest.raises(ValueError, match="hourly_temperatures"):
                build_sizing_recommendations(
                    valid_b,
                    country="NL",
                    hourly_temperatures=cast(Any, bad_temps),
                )

        for overrides in (
            {"floor_area_m2": 0.0},
            {"floor_area_m2": -100.0},
            {"floor_area_m2": float("nan")},
            {"floor_area_m2": True},
            {"num_floors": 0},
            {"num_floors": -1},
            {"num_floors": True},
            {"building_type": ""},
            {"building_type": "OFFICE\x00"},
            {"electricity_demand_kwh_m2_yr": -1.0},
            {"heating_demand_kwh_m2_yr": float("inf")},
        ):
            with pytest.raises(ValueError):
                build_sizing_recommendations(
                    [_building(**overrides)],
                    country="NL",
                    hourly_temperatures=_temps(),
                )

        # Area overflow (zero base demand lets first building pass so sum overflows)
        zero_cfg: Any = {
            "electricity": {"base_demand_w_m2": {"OFFICE": 0.0}},
            "heating": {"specific_loss": {"OFFICE": 0.0}},
        }
        with pytest.raises(ValueError, match="overflowed"):
            build_sizing_recommendations(
                [_building(floor_area_m2=1e308), _building(floor_area_m2=1e308)],
                country="NL",
                hourly_temperatures=_temps(),
                config=zero_cfg,
            )

        for bad_cfg in (
            "not-a-dict",
            {"sizing": "bad"},
            {"sizing": {"solar_yield_kwh_kwp": 0.0}},
            {"sizing": {"solar_yield_kwh_kwp": -100.0}},
            {"sizing": {"solar_yield_kwh_kwp": float("nan")}},
            {"sizing": {"roof_density_kwp_m2": 0.0}},
            {"electricity": "bad"},
            {"electricity": {"base_demand_w_m2": "bad"}},
            {"electricity": {"base_demand_w_m2": {"OFFICE": -5.0}}},
            {"heating": "bad"},
            {"heating": {"specific_loss": "bad"}},
            {"heating": {"specific_loss": {"OFFICE": float("inf")}}},
            {"heating": {"t_set_default": float("nan")}},
        ):
            with pytest.raises(ValueError):
                build_sizing_recommendations(
                    valid_b,
                    country="NL",
                    hourly_temperatures=_temps(),
                    config=cast(Any, bad_cfg),
                )

    async def test_recommend_environment_sizing_async_and_isolation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_db: Any = AsyncMock()
        env: Any = SimpleNamespace(
            id=7,
            user_id=42,
            workspace_id=3,
            country=Country.NL,
            weather_data={"hourly_temperatures": []},
        )
        buildings = [_building(environment_id=7)]

        monkeypatch.setattr(
            sizing_service, "count_buildings", AsyncMock(return_value=1)
        )
        monkeypatch.setattr(
            sizing_service, "get_buildings", AsyncMock(return_value=buildings)
        )
        monkeypatch.setattr(
            ConfigService, "get_calculation_config", AsyncMock(return_value=None)
        )

        resp = await recommend_environment_sizing(fake_db, env, user_id=42)
        assert resp.environment_id == 7
        assert len(resp.recommendations) >= 1

        env_no_weather: Any = SimpleNamespace(
            id=7, user_id=42, workspace_id=None, country="BE", weather_data=None
        )
        resp2 = await recommend_environment_sizing(fake_db, env_no_weather)
        assert resp2.environment_id == 7

        env_explicit_temps: Any = SimpleNamespace(
            id=7,
            user_id=42,
            workspace_id=3,
            country="SE",
            weather_data={"hourly_temperatures": _temps(2.0)},
        )
        resp3 = await recommend_environment_sizing(fake_db, env_explicit_temps)
        assert resp3.environment_id == 7

        with pytest.raises(ValueError, match="db session"):
            await recommend_environment_sizing(cast(Any, None), env)
        with pytest.raises(ValueError, match="environment must not be None"):
            await recommend_environment_sizing(fake_db, cast(Any, None))
        with pytest.raises(ValueError, match="environment.id"):
            await recommend_environment_sizing(
                fake_db, cast(Any, SimpleNamespace(id=True, country="NL"))
            )
        with pytest.raises(ValueError, match="workspace_id"):
            await recommend_environment_sizing(
                fake_db,
                cast(Any, SimpleNamespace(id=7, workspace_id=0, country="NL")),
            )
        with pytest.raises(ValueError, match="does not belong to the requested user"):
            await recommend_environment_sizing(fake_db, env, user_id=99)
        with pytest.raises(ValueError, match="weather_data"):
            await recommend_environment_sizing(
                fake_db,
                cast(
                    Any,
                    SimpleNamespace(
                        id=7, workspace_id=None, country="NL", weather_data="bad"
                    ),
                ),
            )

        monkeypatch.setattr(
            sizing_service, "count_buildings", AsyncMock(return_value=True)
        )
        with pytest.raises(ValueError, match="invalid count"):
            await recommend_environment_sizing(fake_db, env)

        monkeypatch.setattr(
            sizing_service, "count_buildings", AsyncMock(return_value=1)
        )
        monkeypatch.setattr(
            sizing_service,
            "get_buildings",
            AsyncMock(return_value=[_building(environment_id=999)]),
        )
        with pytest.raises(ValueError, match="target environment"):
            await recommend_environment_sizing(fake_db, env)

        monkeypatch.setattr(
            sizing_service, "count_buildings", AsyncMock(return_value=0)
        )
        with pytest.raises(NoBuildingsError):
            await recommend_environment_sizing(fake_db, env)


# ===========================================================================
# 4. app.services.reference_search_service
# ===========================================================================


class TestReferenceSearchServiceHardening:
    def test_escape_ilike_and_query_validation(self) -> None:
        assert escape_ilike(r"100% net_load \ path") == r"100\% net\_load \\ path"
        assert escape_ilike("  flexibility  ") == "flexibility"

        for bad_q in ("", "   ", "abc\x00def", "abc\ndef", 123, "x" * 2001):
            with pytest.raises(ValueError, match="query"):
                escape_ilike(cast(Any, bad_q))

    def test_validate_file_stem_and_corpus_dir_security(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)

        # the stem is only an opaque ragkit document id, never a filesystem path:
        # backslashes, drive letters and control characters are legal POSIX names
        for fp, stem in (
            ("1/references/paper.pdf", "paper"),
            ("1/references/notes\\v2.pdf", "notes\\v2"),
            (r"C:\secret.pdf", r"C:\secret"),
            ("a\x00.pdf", "a\x00"),
        ):
            assert reference_search_service._validate_file_stem(fp) == stem
        for bad_fp in (123, "../escape.pdf", "", "/etc/passwd", "/tmp/evil.pdf"):
            with pytest.raises(ValueError, match="file_path"):
                reference_search_service._validate_file_stem(bad_fp)

        with pytest.raises(ValueError, match="workspace_id"):
            reference_search_service._corpus_dir(0)
        with pytest.raises(ValueError, match="workspace_id"):
            reference_search_service._corpus_dir(cast(Any, True))

        assert reference_search_service._corpus_dir(1) is None

        corpus = tmp_path / "1" / "references"
        corpus.mkdir(parents=True)
        (corpus / "subdir.pdf").mkdir()
        (corpus / "notes.csv").write_text("a,b")
        assert reference_search_service._corpus_dir(1) is None

        outside = tmp_path.parent / f"outside_{tmp_path.name}.pdf"
        outside.write_text("secret")
        outside_dir = tmp_path.parent / f"outside_dir_{tmp_path.name}"
        escape_link = corpus / "escape.pdf"
        try:
            # Escaping symlink alone must be rejected
            escape_link.symlink_to(outside)
            with pytest.raises(ValueError, match="escapes corpus directory"):
                reference_search_service._corpus_dir(1)

            # Even when a valid file coexists with an escaping symlink, reject!
            (corpus / "paper.md").write_text("# paper")
            with pytest.raises(ValueError, match="escapes corpus directory"):
                reference_search_service._corpus_dir(1)

            # Once the escaping symlink is removed, the valid corpus is accepted
            escape_link.unlink()
            assert reference_search_service._corpus_dir(1) == corpus

            outside_dir.mkdir(exist_ok=True)
            ws2 = tmp_path / "2"
            ws2.mkdir()
            (ws2 / "references").symlink_to(outside_dir)
            with pytest.raises(ValueError, match="escapes upload root"):
                reference_search_service._corpus_dir(2)
        finally:
            escape_link.unlink(missing_ok=True)
            outside.unlink(missing_ok=True)
            if outside_dir.exists():
                outside_dir.rmdir()

    async def test_search_reference_metadata_ilike_escape_and_scoping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured_stmts: list[Any] = []

        class _FakeResult:
            def __init__(self, rows: list[Any]) -> None:
                self._rows = rows

            def scalars(self) -> _FakeResult:
                return self

            def all(self) -> list[Any]:
                return self._rows

        fake_row = SimpleNamespace(id=10, workspace_id=2, title="50% grid_flex")
        fake_db: Any = AsyncMock()

        async def _execute(stmt: Any) -> _FakeResult:
            captured_stmts.append(stmt)
            return _FakeResult([fake_row])

        fake_db.execute = _execute
        user: Any = SimpleNamespace(id=5)

        monkeypatch.setattr(
            workspace_repository,
            "list_for_user",
            AsyncMock(return_value=[SimpleNamespace(id=2), SimpleNamespace(id=2)]),
        )
        rows = await search_reference_metadata(
            fake_db, user, r"50%_grid\x", limit=25, offset=5
        )
        assert rows == [fake_row]
        assert len(captured_stmts) == 1
        pg_dialect: Any = postgresql.dialect
        compiled = captured_stmts[0].compile(dialect=pg_dialect())
        sql = str(compiled)
        assert "ILIKE" in sql.upper()
        assert "ESCAPE" in sql.upper()
        assert r"%50\%\_grid\\x%" in compiled.params.values()
        assert 25 in compiled.params.values()
        assert 5 in compiled.params.values()

        monkeypatch.setattr(
            workspace_repository, "list_for_user", AsyncMock(return_value=[])
        )
        assert await search_reference_metadata(fake_db, user, "solar") == []

        monkeypatch.setattr(
            workspace_repository, "get_member", AsyncMock(return_value=None)
        )
        with pytest.raises(HTTPException) as exc_info:
            await search_reference_metadata(fake_db, user, "solar", workspace_id=9)
        assert exc_info.value.status_code == 404

        for bad_limit in (0, -1, 201, True):
            with pytest.raises(ValueError, match="limit"):
                await search_reference_metadata(
                    fake_db, user, "solar", limit=cast(Any, bad_limit)
                )
        for bad_offset in (-1, True):
            with pytest.raises(ValueError, match="offset"):
                await search_reference_metadata(
                    fake_db, user, "solar", offset=cast(Any, bad_offset)
                )
        with pytest.raises(ValueError, match="db session"):
            await search_reference_metadata(cast(Any, None), user, "solar")
        with pytest.raises(ValueError, match="user must not be None"):
            await search_reference_metadata(fake_db, cast(Any, None), "solar")

    async def test_search_references_end_to_end_and_error_handling(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
        fake_db: Any = AsyncMock()
        user: Any = SimpleNamespace(id=3)

        corpus = tmp_path / "1" / "references"
        corpus.mkdir(parents=True)
        (corpus / "paper1.pdf").write_bytes(b"%PDF-1.4")
        (corpus / "paper2.pdf").write_bytes(b"%PDF-1.4")

        ref1 = SimpleNamespace(
            id=11,
            workspace_id=1,
            title="Grid Flex",
            authors="Alice",
            year=2024,
            doi="10.1000/test",
            url="https://example.org/1",
            file_path="1/references/paper1.pdf",
        )
        ref2 = SimpleNamespace(
            id=12,
            workspace_id=1,
            title="Storage",
            authors="Bob",
            year=2023,
            doi=None,
            url=None,
            file_path="1/references/paper2.pdf",
        )
        leaked_ref = SimpleNamespace(
            id=99,
            workspace_id=2,  # wrong workspace; must be ignored
            title="Leaked",
            authors="Eve",
            year=2025,
            doi=None,
            url=None,
            file_path="2/references/leaked.pdf",
        )

        monkeypatch.setattr(
            workspace_repository,
            "get_member",
            AsyncMock(return_value=SimpleNamespace(workspace_id=1, user_id=3)),
        )
        monkeypatch.setattr(
            reference_repository,
            "list_for_workspace",
            AsyncMock(return_value=[ref1, ref2, leaked_ref]),
        )
        monkeypatch.setattr(
            reference_repository,
            "get_by_id",
            AsyncMock(return_value=ref1),
        )

        def _fake_search(query: str, **kwargs: Any) -> SimpleNamespace:
            payload = {
                "retriever": "hybrid",
                "estimated_tokens": 42,
                "articles": [
                    {"id": "paper1", "text": "matched content", "pages": "1-2"},
                    {"id": "leaked", "text": "must be ignored", "pages": "1"},
                ],
                "also_matched": [
                    {"id": "paper2", "pages": "4"},
                    {"id": "uncatalogued", "pages": "1"},
                ],
            }
            return SimpleNamespace(to_dict=lambda: payload)

        fake_mod = _make_ragkit_module(_fake_search)
        monkeypatch.setitem(sys.modules, "ragkit", fake_mod)

        req = ReferenceSearchRequest(
            query="  grid flexibility  ",
            workspace_id=1,
            max_tokens=4000,
            compare=True,
            reference_id=11,
        )
        resp = await search_references(fake_db, user, req)
        assert resp.query == "grid flexibility"
        assert resp.retriever == "hybrid"
        assert resp.estimated_tokens == 42
        assert len(resp.papers) == 1
        assert resp.papers[0].reference_id == 11
        assert len(resp.also_matched) == 1
        assert resp.also_matched[0].reference_id == 12

        monkeypatch.setattr(
            workspace_repository, "list_for_user", AsyncMock(return_value=[])
        )
        empty_resp = await search_references(
            fake_db, user, ReferenceSearchRequest(query="test")
        )
        assert empty_resp.papers == []
        assert empty_resp.retriever is None

        monkeypatch.setattr(
            reference_repository, "get_by_id", AsyncMock(return_value=None)
        )
        with pytest.raises(HTTPException) as exc_nf:
            await search_references(
                fake_db,
                user,
                ReferenceSearchRequest(query="q", workspace_id=1, reference_id=11),
            )
        assert exc_nf.value.status_code == 404

        monkeypatch.setitem(sys.modules, "ragkit", cast(Any, None))
        with pytest.raises(HTTPException) as exc_503:
            await search_references(
                fake_db, user, ReferenceSearchRequest(query="q", workspace_id=1)
            )
        assert exc_503.value.status_code == 503

        def _raise_import(*args: Any, **kwargs: Any) -> Any:
            raise ImportError("no pypdf")

        monkeypatch.setitem(sys.modules, "ragkit", _make_ragkit_module(_raise_import))
        with pytest.raises(HTTPException) as exc_pdf:
            await search_references(
                fake_db, user, ReferenceSearchRequest(query="q", workspace_id=1)
            )
        assert exc_pdf.value.status_code == 503

        def _raise_value(*args: Any, **kwargs: Any) -> Any:
            raise ValueError("bad query")

        monkeypatch.setitem(sys.modules, "ragkit", _make_ragkit_module(_raise_value))
        with pytest.raises(HTTPException) as exc_422:
            await search_references(
                fake_db, user, ReferenceSearchRequest(query="q", workspace_id=1)
            )
        assert exc_422.value.status_code == 422

        for bad_payload in (
            "not-a-mapping",
            {"estimated_tokens": -1},
            {"estimated_tokens": True},
            {"estimated_tokens": 0, "articles": ["bad"]},
            {"estimated_tokens": 0, "articles": [], "also_matched": ["bad"]},
        ):

            def _make_bad_search(payload: Any) -> Any:
                def _search(*args: Any, **kwargs: Any) -> SimpleNamespace:
                    return SimpleNamespace(to_dict=lambda: payload)

                return _search

            monkeypatch.setitem(
                sys.modules,
                "ragkit",
                _make_ragkit_module(_make_bad_search(bad_payload)),
            )
            with pytest.raises(ValueError, match="Retriever"):
                await search_references(
                    fake_db, user, ReferenceSearchRequest(query="q", workspace_id=1)
                )

        outside_idx = tmp_path.parent / f"outside_idx_{tmp_path.name}"
        outside_idx.mkdir(exist_ok=True)
        idx_link = tmp_path / "1" / "references_index"
        idx_link.symlink_to(outside_idx)
        try:
            monkeypatch.setitem(sys.modules, "ragkit", fake_mod)
            with pytest.raises(ValueError, match="Index directory"):
                await search_references(
                    fake_db, user, ReferenceSearchRequest(query="q", workspace_id=1)
                )
        finally:
            idx_link.unlink(missing_ok=True)
            if outside_idx.exists():
                outside_idx.rmdir()

        with pytest.raises(ValueError, match="db session"):
            await search_references(cast(Any, None), user, req)
        with pytest.raises(ValueError, match="user must not be None"):
            await search_references(fake_db, cast(Any, None), req)
        with pytest.raises(ValueError, match="data must not be None"):
            await search_references(fake_db, user, cast(Any, None))
        with pytest.raises(ValueError, match="compare"):
            await search_references(
                fake_db,
                user,
                cast(
                    Any,
                    SimpleNamespace(
                        query="ok",
                        compare="yes",
                        max_tokens=None,
                        workspace_id=1,
                        reference_id=None,
                    ),
                ),
            )
        for bad_tokens in (500, 100_000, True):
            with pytest.raises(ValueError, match="max_tokens"):
                await search_references(
                    fake_db,
                    user,
                    cast(
                        Any,
                        SimpleNamespace(
                            query="ok",
                            compare=False,
                            max_tokens=bad_tokens,
                            workspace_id=1,
                            reference_id=None,
                        ),
                    ),
                )

    async def test_schema_valid_requests_are_served_not_500(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(library_service, "UPLOAD_DIR", tmp_path)
        fake_db: Any = AsyncMock()
        user: Any = SimpleNamespace(id=3)
        corpus = tmp_path / "1" / "references"
        corpus.mkdir(parents=True)
        (corpus / "good.pdf").write_bytes(b"%PDF-1.4")
        (corpus / "notes\\v2.pdf").write_bytes(b"%PDF-1.4")
        good = SimpleNamespace(
            id=1,
            workspace_id=1,
            title="Good",
            authors=None,
            year=2020,
            doi=None,
            url=None,
            file_path="1/references/good.pdf",
        )
        # an upload named r"notes\v2.pdf" is stored verbatim on POSIX: searchable
        poisoned = SimpleNamespace(
            id=2,
            workspace_id=1,
            title="Notes",
            authors=None,
            year=2021,
            doi=None,
            url=None,
            file_path="1/references/notes\\v2.pdf",
        )
        broken = SimpleNamespace(
            id=3,
            workspace_id=1,
            title="Broken",
            authors=None,
            year=2022,
            doi=None,
            url=None,
            file_path="../escape.pdf",
        )
        refs = {r.id: r for r in (good, poisoned, broken)}
        monkeypatch.setattr(
            workspace_repository,
            "list_for_user",
            AsyncMock(return_value=[SimpleNamespace(id=1)]),
        )
        monkeypatch.setattr(
            workspace_repository,
            "get_member",
            AsyncMock(return_value=SimpleNamespace(workspace_id=1, user_id=3)),
        )
        monkeypatch.setattr(
            reference_repository,
            "list_for_workspace",
            AsyncMock(return_value=list(refs.values())),
        )
        monkeypatch.setattr(
            reference_repository,
            "get_by_id",
            AsyncMock(side_effect=lambda _db, ref_id: refs.get(ref_id)),
        )
        queries: list[str] = []
        documents: list[Any] = []

        def _search(query: str, **kwargs: Any) -> SimpleNamespace:
            if not query.strip():
                raise ValueError("query is empty")  # what ragkit does
            queries.append(query)
            documents.append(kwargs["documents"])
            payload = {
                "retriever": "bm25",
                "estimated_tokens": 1,
                "articles": [
                    {"id": "good", "text": "x", "pages": None},
                    {"id": "notes\\v2", "text": "y", "pages": None},
                    {"id": "escape", "text": "z", "pages": None},
                ],
                "also_matched": [],
            }
            return SimpleNamespace(to_dict=lambda: payload)

        monkeypatch.setitem(sys.modules, "ragkit", _make_ragkit_module(_search))

        # multi-line and tab questions reach ragkit unchanged; a backslash in a
        # stored name does not hide the paper, and an unusable stored path hides
        # only its own paper
        for q in ("What is the COP\nof the heat pump?", "COP\tvalues"):
            resp = await search_references(
                fake_db, user, ReferenceSearchRequest(query=q)
            )
            assert [p.title for p in resp.papers] == ["Good", "Notes"]
        assert queries == ["What is the COP\nof the heat pump?", "COP\tvalues"]

        # a blank query is ragkit's to reject: 422, as before hardening
        with pytest.raises(HTTPException) as blank:
            await search_references(fake_db, user, ReferenceSearchRequest(query="   "))
        assert blank.value.status_code == 422
        with pytest.raises(HTTPException) as nul:
            await search_references(
                fake_db, user, ReferenceSearchRequest(query="a\x00b")
            )
        assert nul.value.status_code == 422

        # no workspace or paper has a non-positive id: 404, not a 500
        for wid in (0, -5):
            with pytest.raises(HTTPException) as ws_nf:
                await search_references(
                    fake_db, user, ReferenceSearchRequest(query="cop", workspace_id=wid)
                )
            assert ws_nf.value.status_code == 404
        resp = await search_references(
            fake_db, user, ReferenceSearchRequest(query="cop", reference_id=2)
        )
        assert documents[-1] == ["notes\\v2"]
        assert [p.title for p in resp.papers] == ["Good", "Notes"]
        for rid in (0, 3):  # 3 is the paper whose stored path is unusable
            with pytest.raises(HTTPException) as ref_nf:
                await search_references(
                    fake_db, user, ReferenceSearchRequest(query="cop", reference_id=rid)
                )
            assert ref_nf.value.status_code == 404


# ===========================================================================
# 5. app.services.engine_registry
# ===========================================================================


class TestEngineRegistryHardening:
    def test_listings_lookups_and_immutability(self) -> None:
        engines = list_engines()
        assert len(engines) >= 1
        assert engines[0].id == "ezcross"

        # Caller list mutation does not affect registry
        engines.clear()
        assert len(list_engines()) >= 1

        # Frozen dataclass prevents attribute mutation
        engine = get_engine("ezcross")
        assert engine is not None
        with pytest.raises(FrozenInstanceError):
            cast(Any, engine).id = "hacked"
        assert get_engine("nonexistent_engine") is None

        algos = list_algorithms(engine_id="ezcross", service="optimisation")
        assert len(algos) >= 1
        algos.clear()
        assert len(list_algorithms(engine_id="ezcross", service="optimisation")) >= 1

        algo = get_algorithm("milp", engine_id="ezcross")
        assert algo is not None
        assert algo.id == "milp"
        assert get_algorithm("nonexistent_algo") is None

    def test_input_validation_rejects_malformed_identifiers(self) -> None:
        for bad in ("", "   ", "ezcross\x00", "ezcross\n", 123, True, "a" * 129):
            with pytest.raises(ValueError):
                list_algorithms(engine_id=cast(Any, bad))
            if not (isinstance(bad, str) and not bad.strip()):
                with pytest.raises(ValueError):
                    list_algorithms(service=cast(Any, bad))
            with pytest.raises(ValueError):
                get_engine(cast(Any, bad))
            with pytest.raises(ValueError):
                get_algorithm(cast(Any, bad))

    def test_empty_service_filter_matches_nothing_like_upstream(self) -> None:
        # GET /engines/{id}/algorithms?service= sends "": upstream returns [] (HTTP
        # 200), so the wrapper must too instead of raising into an HTTP 500.
        assert list_algorithms(engine_id="ezcross", service="") == []
        assert list_algorithms(service="   ") == []

    def test_upstream_duplicate_and_malformed_entry_protection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dup_engine = EngineInfo(id="ezcross", name="Dup", description="desc")
        monkeypatch.setattr(
            engine_registry, "_upstream_list_engines", lambda: [dup_engine, dup_engine]
        )
        with pytest.raises(ValueError, match="Duplicate engine id"):
            list_engines()

        monkeypatch.setattr(
            engine_registry, "_upstream_list_engines", lambda: ["not-an-engine"]
        )
        with pytest.raises(ValueError, match="EngineInfo"):
            list_engines()

        bad_desc_engine = EngineInfo(id="e1", name="E1", description="bad\x00desc")
        monkeypatch.setattr(
            engine_registry, "_upstream_list_engines", lambda: [bad_desc_engine]
        )
        with pytest.raises(ValueError, match="control characters"):
            list_engines()

        long_desc_engine = EngineInfo(id="e1", name="E1", description="x" * 2001)
        monkeypatch.setattr(
            engine_registry, "_upstream_list_engines", lambda: [long_desc_engine]
        )
        with pytest.raises(ValueError, match="2000"):
            list_engines()

        # The EngineInfo dataclass owns the type check for its fields;
        # list_engines still rejects entries that bypassed it.
        with pytest.raises(TypeError, match="must be a str"):
            EngineInfo(id="e1", name="E1", description=cast(Any, 123))
        non_str_desc = EngineInfo(id="e1", name="E1", description="ok")
        object.__setattr__(non_str_desc, "description", 123)
        monkeypatch.setattr(
            engine_registry, "_upstream_list_engines", lambda: [non_str_desc]
        )
        with pytest.raises(ValueError, match="string"):
            list_engines()

        dup_algo = AlgorithmInfo(
            id="milp",
            name="MILP",
            description="desc",
            service="optimisation",
            engine_id="ezcross",
        )
        other_algo = AlgorithmInfo(
            id="lstm",
            name="LSTM",
            description="desc",
            service="forecasting",
            engine_id="other",
        )
        monkeypatch.setattr(
            engine_registry,
            "_upstream_list_algorithms",
            lambda **kw: [dup_algo, dup_algo],
        )
        with pytest.raises(ValueError, match="Duplicate algorithm"):
            list_algorithms()

        monkeypatch.setattr(
            engine_registry,
            "_upstream_list_algorithms",
            lambda **kw: ["not-an-algo"],
        )
        with pytest.raises(ValueError, match="AlgorithmInfo"):
            list_algorithms()

        # Defense-in-depth post-filtering when upstream ignores filters
        monkeypatch.setattr(
            engine_registry,
            "_upstream_list_algorithms",
            lambda **kw: [dup_algo, other_algo],
        )
        filtered = list_algorithms(engine_id="ezcross", service="optimisation")
        assert [a.id for a in filtered] == ["milp"]
        assert list_algorithms(engine_id="ezcross", service="forecasting") == []
