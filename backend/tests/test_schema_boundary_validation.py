"""Unit tests for Pydantic v2 boundary and finiteness validation on core schemas.

Covers both valid boundary acceptance (edge min/max values, minimal payloads)
and invalid input rejection (NaN, +Inf, -Inf, negative capacities/areas/powers,
out-of-range efficiencies/weights/years/coordinates, blank/whitespace strings,
invalid enums, inverted SoC/MPC ranges, and non-finite nested JSON mappings).
"""

from __future__ import annotations

import math
import os
from typing import Any

import pytest
from pydantic import ValidationError

# Allow standalone `--noconftest` execution without requiring a live .env file.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://digires:digires_dev@localhost:5432/digires_test",
)
os.environ.setdefault(
    "SECRET_KEY", "test-secret-key-for-schema-boundary-validation-0123456789"
)

from app.models.enums import AlgorithmType, SimulationScope, WorkspaceRole  # noqa: E402
from app.schemas.algorithm_comparison import (  # noqa: E402
    AlgorithmComparisonRequest,
    SimulationComparisonRequest,
)
from app.schemas.asset import AssetCreate, AssetUpdate  # noqa: E402
from app.schemas.building import BuildingCreate, BuildingUpdate  # noqa: E402
from app.schemas.comparison import AlgorithmComparisonCreate  # noqa: E402
from app.schemas.environment import EnvironmentCreate, EnvironmentUpdate  # noqa: E402
from app.schemas.lec import (  # noqa: E402
    LECBuildingAdd,
    LECCreate,
    LECTopologies,
    LECTopologyRow,
    LECUpdate,
)
from app.schemas.scenario import ScenarioCreate, ScenarioParameters  # noqa: E402
from app.schemas.simulation import SimulationCreate  # noqa: E402
from app.schemas.strategy import StrategyCreate  # noqa: E402
from app.schemas.workspace import (  # noqa: E402
    WorkspaceCreate,
    WorkspaceInviteCreate,
    WorkspaceUpdate,
)

NON_FINITE_FLOATS = [math.nan, math.inf, -math.inf]
BLANK_STRINGS = ["", " ", "\t\n  "]


def _valid_comparison_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "year": 2024,
        "pv_factor": 1.0,
        "bat_capacity_kwh": 200.0,
        "bat_power_kw": 100.0,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_initial": 0.5,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "power_contract_kw": 150.0,
        "mpc_horizon_hours": 24,
        "mpc_step_hours": 4,
    }
    base.update(overrides)
    return base


def _valid_lec_topology_row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "bus": 1,
        "name": "Main Bus",
        "ps_limit_kw": 450.0,
        "ph_limit_kw": 120.0,
        "soc_ini_pct": 50.0,
        "soc_max_pct": 90.0,
        "soc_min_pct": 10.0,
        "pess_limit_kw": 80.0,
        "battery_capacity_kwh": 160.0,
        "e_cycle": 1.0,
        "pess_ramp_kw": 80.0,
        "eff_ch_pct": 95.0,
        "eff_dis_pct": 95.0,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Environment schemas
# ---------------------------------------------------------------------------


class TestEnvironmentSchemas:
    @pytest.mark.parametrize(
        "payload",
        [
            {"name": "A"},
            {
                "name": "South Pole Site",
                "environment_type": "BUILDING",
                "country": "BE",
                "latitude": -90.0,
                "longitude": -180.0,
            },
            {
                "name": "North Pole Site",
                "environment_type": "LEC",
                "country": "SE",
                "latitude": 90.0,
                "longitude": 180.0,
            },
            {"name": "Null Island", "latitude": 0.0, "longitude": 0.0},
        ],
    )
    def test_environment_create_valid_boundaries(self, payload: dict[str, Any]) -> None:
        model = EnvironmentCreate(**payload)
        assert model.name == payload["name"]

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_environment_create_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            EnvironmentCreate(name=bad_name)

    @pytest.mark.parametrize("field", ["latitude", "longitude"])
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_environment_create_rejects_non_finite_coords(
        self, field: str, bad_val: float
    ) -> None:
        payload: dict[str, Any] = {"name": "Site", field: bad_val}
        with pytest.raises(ValidationError):
            EnvironmentCreate(**payload)

    @pytest.mark.parametrize(
        "payload",
        [
            {"name": "Site", "latitude": -90.01},
            {"name": "Site", "latitude": 90.01},
            {"name": "Site", "longitude": -180.01},
            {"name": "Site", "longitude": 180.01},
            {"name": "Site", "country": "DE"},
            {"name": "Site", "environment_type": "CAMPUS"},
        ],
    )
    def test_environment_create_rejects_out_of_range_and_enums(
        self, payload: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            EnvironmentCreate(**payload)

    def test_environment_update_valid_partial(self) -> None:
        model = EnvironmentUpdate(
            name="Updated",
            latitude=52.37,
            longitude=4.89,
            metadata={"nested": {"values": [1.0, 2.5]}},
        )
        assert model.name == "Updated"

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_environment_update_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            EnvironmentUpdate(name=bad_name)

    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_environment_update_rejects_non_finite_metadata(
        self, bad_val: float
    ) -> None:
        with pytest.raises(ValidationError):
            EnvironmentUpdate(metadata={"canvas": {"scale": [1.0, bad_val]}})


# ---------------------------------------------------------------------------
# Building schemas
# ---------------------------------------------------------------------------


class TestBuildingSchemas:
    @pytest.mark.parametrize(
        "payload",
        [
            {
                "name": "Tiny Shed",
                "building_type": "RESIDENTIAL",
                "floor_area_m2": 0.01,
                "num_floors": 1,
                "construction_year": 1800,
                "height_m": 0.0,
                "latitude": -90.0,
                "longitude": -180.0,
                "heating_demand_kwh_m2_yr": 0.0,
                "cooling_demand_kwh_m2_yr": 0.0,
                "electricity_demand_kwh_m2_yr": 0.0,
            },
            {
                "name": "Mega Tower",
                "building_type": "MIXED",
                "floor_area_m2": 1_000_000.0,
                "num_floors": 200,
                "construction_year": 2100,
                "height_m": 1000.0,
                "latitude": 90.0,
                "longitude": 180.0,
                "heating_demand_kwh_m2_yr": 10_000.0,
                "cooling_demand_kwh_m2_yr": 10_000.0,
                "electricity_demand_kwh_m2_yr": 10_000.0,
            },
        ],
    )
    def test_building_create_valid_boundaries(self, payload: dict[str, Any]) -> None:
        model = BuildingCreate(**payload)
        assert model.floor_area_m2 == payload["floor_area_m2"]

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_building_create_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            BuildingCreate(name=bad_name, building_type="OFFICE", floor_area_m2=100.0)

    @pytest.mark.parametrize(
        "field",
        [
            "floor_area_m2",
            "height_m",
            "latitude",
            "longitude",
            "heating_demand_kwh_m2_yr",
            "cooling_demand_kwh_m2_yr",
            "electricity_demand_kwh_m2_yr",
        ],
    )
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_building_create_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        payload: dict[str, Any] = {
            "name": "Office",
            "building_type": "OFFICE",
            "floor_area_m2": 500.0,
        }
        payload[field] = bad_val
        with pytest.raises(ValidationError):
            BuildingCreate(**payload)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"floor_area_m2": 0.0},
            {"floor_area_m2": -50.0},
            {"floor_area_m2": 1_000_000.1},
            {"num_floors": 0},
            {"num_floors": -1},
            {"construction_year": 1799},
            {"construction_year": 2101},
            {"height_m": -0.1},
            {"heating_demand_kwh_m2_yr": -1.0},
            {"cooling_demand_kwh_m2_yr": -1.0},
            {"electricity_demand_kwh_m2_yr": -1.0},
            {"building_type": "CASTLE"},
        ],
    )
    def test_building_create_rejects_invalid_bounds(
        self, overrides: dict[str, Any]
    ) -> None:
        payload: dict[str, Any] = {
            "name": "Office",
            "building_type": "OFFICE",
            "floor_area_m2": 500.0,
        }
        payload.update(overrides)
        with pytest.raises(ValidationError):
            BuildingCreate(**payload)

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_building_update_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            BuildingUpdate(name=bad_name)

    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_building_update_rejects_non_finite_area(self, bad_val: float) -> None:
        with pytest.raises(ValidationError):
            BuildingUpdate(floor_area_m2=bad_val)


# ---------------------------------------------------------------------------
# Asset schemas
# ---------------------------------------------------------------------------


class TestAssetSchemas:
    @pytest.mark.parametrize(
        "payload",
        [
            {
                "name": "Micro PV",
                "asset_type": "SOLAR_PV",
                "capacity_kw": 0.001,
                "storage_kwh": 0.0,
                "efficiency": 0.01,
                "building_id": 1,
            },
            {
                "name": "Grid Battery",
                "asset_type": "BATTERY",
                "capacity_kw": 1_000_000.0,
                "storage_kwh": 10_000_000.0,
                "efficiency": 1.0,
                "metadata": {"chemistry": "LFP", "c_rate": 0.5},
            },
        ],
    )
    def test_asset_create_valid_boundaries(self, payload: dict[str, Any]) -> None:
        model = AssetCreate(**payload)
        assert model.capacity_kw == payload["capacity_kw"]

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_asset_create_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            AssetCreate(name=bad_name, asset_type="SOLAR_PV", capacity_kw=10.0)

    @pytest.mark.parametrize("field", ["capacity_kw", "storage_kwh", "efficiency"])
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_asset_create_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        payload: dict[str, Any] = {
            "name": "BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
        }
        payload[field] = bad_val
        with pytest.raises(ValidationError):
            AssetCreate(**payload)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"capacity_kw": 0.0},
            {"capacity_kw": -10.0},
            {"storage_kwh": -1.0},
            {"efficiency": 0.0},
            {"efficiency": -0.1},
            {"efficiency": 1.01},
            {"building_id": 0},
            {"building_id": -5},
            {"asset_type": "NUCLEAR"},
            {"metadata": {"tilt_deg": math.nan}},
            {"metadata": {"losses": [0.1, math.inf]}},
        ],
    )
    def test_asset_create_rejects_invalid_bounds(
        self, overrides: dict[str, Any]
    ) -> None:
        payload: dict[str, Any] = {
            "name": "BESS",
            "asset_type": "BATTERY",
            "capacity_kw": 50.0,
        }
        payload.update(overrides)
        with pytest.raises(ValidationError):
            AssetCreate(**payload)

    @pytest.mark.parametrize(
        "payload",
        [
            {"name": "   "},
            {"capacity_kw": 0.0},
            {"capacity_kw": math.inf},
            {"storage_kwh": -0.1},
            {"efficiency": 0.0},
            {"efficiency": 1.5},
            {"building_id": 0},
            {"metadata": {"x": -math.inf}},
        ],
    )
    def test_asset_update_rejects_invalid_values(self, payload: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            AssetUpdate(**payload)


# ---------------------------------------------------------------------------
# Scenario schemas
# ---------------------------------------------------------------------------


class TestScenarioSchemas:
    def test_scenario_parameters_valid_boundaries(self) -> None:
        low = ScenarioParameters(
            self_consumption_weight=0.0,
            market_weight=0.0,
            horizon_hours=1,
            pv_factor=0.1,
            bess_factor=0.1,
            power_contract_kw=0.01,
            sim_year=2000,
            building_id=1,
            lec_id=1,
        )
        high = ScenarioParameters(
            self_consumption_weight=1.0,
            market_weight=1.0,
            horizon_hours=8760,
            pv_factor=10.0,
            bess_factor=10.0,
            power_contract_kw=100_000.0,
            sim_year=2100,
        )
        assert low.self_consumption_weight == 0.0
        assert high.market_weight == 1.0

    @pytest.mark.parametrize(
        "field",
        [
            "self_consumption_weight",
            "market_weight",
            "pv_factor",
            "bess_factor",
            "power_contract_kw",
        ],
    )
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_scenario_parameters_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        payload: dict[str, Any] = {field: bad_val}
        with pytest.raises(ValidationError):
            ScenarioParameters(**payload)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"self_consumption_weight": -0.01},
            {"self_consumption_weight": 1.01},
            {"market_weight": -0.01},
            {"market_weight": 1.01},
            {"horizon_hours": 0},
            {"horizon_hours": 8761},
            {"pv_factor": 0.05},
            {"bess_factor": 10.5},
            {"power_contract_kw": 0.0},
            {"power_contract_kw": -10.0},
            {"sim_year": 1999},
            {"sim_year": 2101},
            {"building_id": 0},
            {"lec_id": -1},
            {"price_assumption": "median"},
        ],
    )
    def test_scenario_parameters_rejects_invalid_bounds(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            ScenarioParameters(**kwargs)

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_scenario_create_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            ScenarioCreate(name=bad_name, strategy="BALANCED")


# ---------------------------------------------------------------------------
# Strategy schemas
# ---------------------------------------------------------------------------


class TestStrategySchemas:
    def test_strategy_create_valid(self) -> None:
        model = StrategyCreate(
            name="MILP Base",
            scope=SimulationScope.BUILDING,
            building_id=1,
            algorithm=AlgorithmType.MILP,
            parameters={"solver_gap": 0.01, "weights": [0.5, 0.5]},
        )
        assert model.name == "MILP Base"

    @pytest.mark.parametrize("bad_name", BLANK_STRINGS)
    def test_strategy_create_rejects_blank_name(self, bad_name: str) -> None:
        with pytest.raises(ValidationError):
            StrategyCreate(
                name=bad_name,
                scope=SimulationScope.BUILDING,
                building_id=1,
                algorithm=AlgorithmType.MILP,
            )

    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_strategy_create_rejects_non_finite_parameters(
        self, bad_val: float
    ) -> None:
        with pytest.raises(ValidationError):
            StrategyCreate(
                name="Bad Params",
                scope=SimulationScope.BUILDING,
                building_id=1,
                algorithm=AlgorithmType.MPC,
                parameters={"nested": {"penalty": bad_val}},
            )

    @pytest.mark.parametrize("kwargs", [{"building_id": 0}, {"lec_id": -3}])
    def test_strategy_create_rejects_non_positive_ids(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            StrategyCreate(
                name="Bad ID",
                scope=SimulationScope.BUILDING,
                algorithm=AlgorithmType.RULE_BASED,
                **kwargs,
            )


# ---------------------------------------------------------------------------
# Simulation schemas
# ---------------------------------------------------------------------------


class TestSimulationSchemas:
    def test_simulation_create_valid_boundaries(self) -> None:
        low = SimulationCreate(
            horizon_hours=1,
            sim_year=2000,
            pv_factor=0.1,
            bess_factor=0.1,
            power_contract_kw=0.01,
        )
        high = SimulationCreate(
            horizon_hours=8760,
            sim_year=2100,
            pv_factor=10.0,
            bess_factor=10.0,
            power_contract_kw=50_000.0,
        )
        assert low.horizon_hours == 1
        assert high.sim_year == 2100

    @pytest.mark.parametrize("field", ["pv_factor", "bess_factor", "power_contract_kw"])
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_simulation_create_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        payload: dict[str, Any] = {field: bad_val}
        with pytest.raises(ValidationError):
            SimulationCreate(**payload)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"horizon_hours": 0},
            {"horizon_hours": 8761},
            {"sim_year": 1999},
            {"sim_year": 2101},
            {"pv_factor": 0.0},
            {"pv_factor": -1.0},
            {"bess_factor": 0.0},
            {"bess_factor": 10.1},
            {"power_contract_kw": 0.0},
            {"power_contract_kw": -5.0},
        ],
    )
    def test_simulation_create_rejects_invalid_bounds(
        self, kwargs: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            SimulationCreate(**kwargs)


# ---------------------------------------------------------------------------
# Comparison schemas
# ---------------------------------------------------------------------------


class TestComparisonSchemas:
    @pytest.mark.parametrize(
        "overrides",
        [
            {},
            {
                "year": 2000,
                "pv_factor": 0.0,
                "soc_min": 0.0,
                "soc_initial": 0.0,
                "soc_max": 0.0,
                "charge_efficiency": 1.0,
                "discharge_efficiency": 1.0,
                "mpc_horizon_hours": 1,
                "mpc_step_hours": 1,
            },
            {
                "year": 2100,
                "pv_factor": 100.0,
                "soc_min": 0.0,
                "soc_initial": 1.0,
                "soc_max": 1.0,
                "mpc_horizon_hours": 168,
                "mpc_step_hours": 24,
            },
        ],
    )
    def test_algorithm_comparison_create_valid_boundaries(
        self, overrides: dict[str, Any]
    ) -> None:
        model = AlgorithmComparisonCreate(**_valid_comparison_payload(**overrides))
        assert model.soc_min <= model.soc_initial <= model.soc_max

    @pytest.mark.parametrize(
        "field",
        [
            "pv_factor",
            "bat_capacity_kwh",
            "bat_power_kw",
            "soc_min",
            "soc_max",
            "soc_initial",
            "charge_efficiency",
            "discharge_efficiency",
            "power_contract_kw",
        ],
    )
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_algorithm_comparison_create_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        with pytest.raises(ValidationError):
            AlgorithmComparisonCreate(**_valid_comparison_payload(**{field: bad_val}))

    @pytest.mark.parametrize(
        "overrides",
        [
            {"year": 1999},
            {"year": 2101},
            {"pv_factor": -0.1},
            {"pv_factor": 100.1},
            {"bat_capacity_kwh": 0.0},
            {"bat_capacity_kwh": -10.0},
            {"bat_power_kw": 0.0},
            {"bat_power_kw": -1.0},
            {"charge_efficiency": 0.0},
            {"charge_efficiency": 1.05},
            {"discharge_efficiency": 0.0},
            {"discharge_efficiency": -0.5},
            {"power_contract_kw": 0.0},
            {"power_contract_kw": -100.0},
            # Inverted SoC bounds & out-of-band initial SoC
            {"soc_min": 0.8, "soc_max": 0.2, "soc_initial": 0.5},
            {"soc_min": 0.2, "soc_max": 0.8, "soc_initial": 0.1},
            {"soc_min": 0.2, "soc_max": 0.8, "soc_initial": 0.9},
            # MPC step larger than MPC horizon
            {"mpc_horizon_hours": 4, "mpc_step_hours": 6},
        ],
    )
    def test_algorithm_comparison_create_rejects_invalid_ranges(
        self, overrides: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            AlgorithmComparisonCreate(**_valid_comparison_payload(**overrides))


# ---------------------------------------------------------------------------
# LEC schemas
# ---------------------------------------------------------------------------


class TestLECSchemas:
    def test_lec_topology_row_valid_boundaries(self) -> None:
        zero_battery = LECTopologyRow(
            **_valid_lec_topology_row(
                ps_limit_kw=0.0,
                ph_limit_kw=0.0,
                soc_min_pct=0.0,
                soc_ini_pct=0.0,
                soc_max_pct=0.0,
                pess_limit_kw=0.0,
                battery_capacity_kwh=0.0,
                e_cycle=0.0,
                pess_ramp_kw=0.0,
                eff_ch_pct=0.0,
                eff_dis_pct=0.0,
            )
        )
        full_battery = LECTopologyRow(
            **_valid_lec_topology_row(
                soc_min_pct=0.0,
                soc_ini_pct=100.0,
                soc_max_pct=100.0,
                eff_ch_pct=100.0,
                eff_dis_pct=100.0,
            )
        )
        assert zero_battery.battery_capacity_kwh == 0.0
        assert full_battery.eff_ch_pct == 100.0

    @pytest.mark.parametrize(
        "field",
        [
            "ps_limit_kw",
            "ph_limit_kw",
            "soc_ini_pct",
            "soc_max_pct",
            "soc_min_pct",
            "pess_limit_kw",
            "battery_capacity_kwh",
            "e_cycle",
            "pess_ramp_kw",
            "eff_ch_pct",
            "eff_dis_pct",
        ],
    )
    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_lec_topology_row_rejects_non_finite_floats(
        self, field: str, bad_val: float
    ) -> None:
        with pytest.raises(ValidationError):
            LECTopologyRow(**_valid_lec_topology_row(**{field: bad_val}))

    @pytest.mark.parametrize(
        "overrides",
        [
            {"bus": 0},
            {"name": "   "},
            {"ps_limit_kw": -1.0},
            {"ph_limit_kw": -1.0},
            {"pess_limit_kw": -1.0},
            {"battery_capacity_kwh": -1.0},
            {"e_cycle": -0.1},
            {"pess_ramp_kw": -0.1},
            {"eff_ch_pct": -1.0},
            {"eff_ch_pct": 100.1},
            {"eff_dis_pct": 101.0},
            # Inverted SoC percentage bounds
            {"soc_min_pct": 80.0, "soc_max_pct": 20.0, "soc_ini_pct": 50.0},
            {"soc_min_pct": 20.0, "soc_max_pct": 80.0, "soc_ini_pct": 10.0},
            {"soc_min_pct": 20.0, "soc_max_pct": 80.0, "soc_ini_pct": 90.0},
        ],
    )
    def test_lec_topology_row_rejects_invalid_bounds(
        self, overrides: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            LECTopologyRow(**_valid_lec_topology_row(**overrides))

    @pytest.mark.parametrize("bad_key", BLANK_STRINGS)
    def test_lec_topologies_rejects_blank_group_key(self, bad_key: str) -> None:
        with pytest.raises(ValidationError):
            LECTopologies(topologies={bad_key: []})

    def test_lec_create_and_update_valid_and_invalid(self) -> None:
        created = LECCreate(name="North Grid", transformer_capacity_kw=0.5)
        assert created.transformer_capacity_kw == 0.5
        updated = LECUpdate(name="South Grid", transformer_capacity_kw=500.0)
        assert updated.name == "South Grid"

        for bad_name in BLANK_STRINGS:
            with pytest.raises(ValidationError):
                LECCreate(name=bad_name, transformer_capacity_kw=100.0)
            with pytest.raises(ValidationError):
                LECUpdate(name=bad_name)

        for bad_cap in [0.0, -50.0, *NON_FINITE_FLOATS]:
            with pytest.raises(ValidationError):
                LECCreate(name="Grid", transformer_capacity_kw=bad_cap)
            with pytest.raises(ValidationError):
                LECUpdate(transformer_capacity_kw=bad_cap)

    def test_lec_building_add_positive_id(self) -> None:
        assert LECBuildingAdd(building_id=1).building_id == 1
        for bad_id in [0, -1]:
            with pytest.raises(ValidationError):
                LECBuildingAdd(building_id=bad_id)


# ---------------------------------------------------------------------------
# Workspace schemas
# ---------------------------------------------------------------------------


class TestWorkspaceSchemas:
    def test_workspace_create_and_update_valid(self) -> None:
        created = WorkspaceCreate(name="Lab EMS", slug="lab-ems", description="Test")
        assert created.slug == "lab-ems"
        updated = WorkspaceUpdate(name="Lab EMS v2")
        assert updated.name == "Lab EMS v2"
        invite = WorkspaceInviteCreate(
            email="researcher@example.com", role=WorkspaceRole.ADMIN
        )
        assert invite.role == WorkspaceRole.ADMIN

    @pytest.mark.parametrize("bad_val", BLANK_STRINGS)
    def test_workspace_rejects_blank_name_and_slug(self, bad_val: str) -> None:
        with pytest.raises(ValidationError):
            WorkspaceCreate(name=bad_val)
        with pytest.raises(ValidationError):
            WorkspaceCreate(name="Valid", slug=bad_val)
        with pytest.raises(ValidationError):
            WorkspaceUpdate(name=bad_val)

    def test_workspace_invite_rejects_invalid_email_and_role(self) -> None:
        with pytest.raises(ValidationError):
            WorkspaceInviteCreate(email="not-an-email")
        with pytest.raises(ValidationError):
            WorkspaceInviteCreate(
                email="user@example.com",
                role="SUPERADMIN",  # type: ignore[arg-type]
            )


# ---------------------------------------------------------------------------
# Multi-algorithm comparison request schemas
# ---------------------------------------------------------------------------


class TestAlgorithmComparisonRequestSchemas:
    def test_algorithm_comparison_request_valid_boundaries(self) -> None:
        model = AlgorithmComparisonRequest(
            algorithm_names=["rule_based", "milp"],
            environment_id=1,
            horizon_hours=1,
            pv_forecast_p50=[0.0, 12.5],
            demand_forecast=[-1.0, 0.0, 25.0],
            timeout_seconds=1.0,
        )
        assert model.timeout_seconds == 1.0

    @pytest.mark.parametrize("bad_val", NON_FINITE_FLOATS)
    def test_algorithm_comparison_request_rejects_non_finite_values(
        self, bad_val: float
    ) -> None:
        with pytest.raises(ValidationError):
            AlgorithmComparisonRequest(
                algorithm_names=["rule_based", "milp"],
                environment_id=1,
                pv_forecast_p50=[0.0, bad_val],
                demand_forecast=[1.0, 2.0],
            )
        with pytest.raises(ValidationError):
            AlgorithmComparisonRequest(
                algorithm_names=["rule_based", "milp"],
                environment_id=1,
                pv_forecast_p50=[0.0, 1.0],
                demand_forecast=[1.0, bad_val],
            )
        with pytest.raises(ValidationError):
            AlgorithmComparisonRequest(
                algorithm_names=["rule_based", "milp"],
                environment_id=1,
                pv_forecast_p50=[0.0],
                demand_forecast=[1.0],
                timeout_seconds=bad_val,
            )

    @pytest.mark.parametrize(
        "overrides",
        [
            {"algorithm_names": ["only_one"]},
            {"algorithm_names": ["rule_based", "   "]},
            {"environment_id": 0},
            {"horizon_hours": 0},
            {"horizon_hours": 8761},
            {"pv_forecast_p50": []},
            {"pv_forecast_p50": [-0.1]},
            {"demand_forecast": []},
            {"timeout_seconds": 0.5},
            {"timeout_seconds": 601.0},
        ],
    )
    def test_algorithm_comparison_request_rejects_invalid_bounds(
        self, overrides: dict[str, Any]
    ) -> None:
        base: dict[str, Any] = {
            "algorithm_names": ["rule_based", "milp"],
            "environment_id": 1,
            "pv_forecast_p50": [0.0, 5.0],
            "demand_forecast": [2.0, 3.0],
        }
        base.update(overrides)
        with pytest.raises(ValidationError):
            AlgorithmComparisonRequest(**base)

    def test_simulation_comparison_request_valid_and_invalid(self) -> None:
        valid = SimulationComparisonRequest(
            algorithms=["rule_based", "milp"], timeout_seconds=600.0
        )
        assert valid.timeout_seconds == 600.0

        for bad_val in NON_FINITE_FLOATS:
            with pytest.raises(ValidationError):
                SimulationComparisonRequest(
                    algorithms=["rule_based", "milp"], timeout_seconds=bad_val
                )
        for bad_name in BLANK_STRINGS:
            with pytest.raises(ValidationError):
                SimulationComparisonRequest(algorithms=["rule_based", bad_name])


# ---------------------------------------------------------------------------
# JSON deserialization guardrails (non-standard JSON NaN/Infinity tokens)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_json_deserialization_rejects_non_finite_tokens(token: str) -> None:
    with pytest.raises(ValidationError):
        SimulationCreate.model_validate_json(f'{{"power_contract_kw": {token}}}')
    with pytest.raises(ValidationError):
        LECCreate.model_validate_json(
            f'{{"name": "Grid", "transformer_capacity_kw": {token}}}'
        )
    with pytest.raises(ValidationError):
        ScenarioParameters.model_validate_json(
            f'{{"self_consumption_weight": {token}}}'
        )
    with pytest.raises(ValidationError):
        AssetCreate.model_validate_json(
            f'{{"name": "PV", "asset_type": "SOLAR_PV", "capacity_kw": {token}}}'
        )
