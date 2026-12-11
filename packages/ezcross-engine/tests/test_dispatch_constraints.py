from __future__ import annotations

from typing import Literal

import pytest
from pydantic import ValidationError

from ezcross_engine import Building, District, ForecastBundle, Network, Scenario
from ezcross_engine.algorithms import network_milp
from ezcross_engine.algorithms.district_milp import DistrictMILP
from ezcross_engine.algorithms.milp import MILPDispatch
from ezcross_engine.algorithms.network_milp import NetworkMILP
from ezcross_engine.algorithms.rule_based import RuleBasedDispatch
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery
from ezcross_engine.results import OptimisationStatus, Solution

_Tier = Literal["district", "network"]


def _building(
    demand: tuple[float, ...],
    pv: tuple[float, ...],
    *,
    battery: Battery | None = None,
    cadence: int = 60,
    name: str = "building",
) -> Building:
    return Building(
        name=name,
        energy_profile=EnergyProfile(values=demand, unit="kW", cadence_minutes=cadence),
        pv_generation=EnergyProfile(values=pv, unit="kW", cadence_minutes=cadence),
        battery=battery,
    )


def _scenario(district: District, *, offset: int = 0) -> Scenario:
    building = district.buildings[0]
    assert building.pv_generation is not None
    return Scenario(
        name="dispatch",
        district=district,
        forecasts=ForecastBundle(
            demand=building.energy_profile.to_timeseries(kind="electric_demand"),
            pv=building.pv_generation.to_timeseries(kind="pv_generation"),
        ),
        start_offset_hours=offset,
        horizon_hours=district.horizon_hours,
    )


def _battery(
    *,
    charge_kw: float = 10.0,
    discharge_kw: float = 10.0,
    charge_efficiency: float = 1.0,
    cycles: float = 24.0,
    ramp: float | None = None,
    soc_min: float = 0.1,
) -> Battery:
    return Battery(
        name="storage",
        capacity_kwh=10.0,
        max_charge_kw=charge_kw,
        max_discharge_kw=discharge_kw,
        charge_efficiency=charge_efficiency,
        discharge_efficiency=1.0,
        max_cycles_per_day=cycles,
        ramp_kw_per_hour=ramp,
        soc_min=soc_min,
    )


def _solve(
    district: District,
    tier: _Tier,
    *,
    substation_limit: float | None = None,
    validate_network: bool = True,
) -> Solution:
    pytest.importorskip("pyomo.environ")
    if network_milp._find_solver() is None:
        pytest.skip("no Pyomo MILP solver available")
    if tier == "district":
        return DistrictMILP().solve(_scenario(district))
    network_fields = {
        "districts": (district,),
        "horizon_hours": district.horizon_hours,
        "timestep_minutes": district.timestep_minutes,
        "substation_limit_kw": substation_limit,
    }
    network = (
        Network(**network_fields)
        if validate_network
        else Network.model_construct(**network_fields)
    )
    return NetworkMILP().solve(network)


def test_rule_based_fills_the_battery_with_lossy_charging() -> None:
    battery = _battery(charge_kw=32.0, charge_efficiency=0.5)
    building = _building((0.0,), (32.0,), battery=battery, cadence=15)
    district = District(buildings=(building,), horizon_hours=1, timestep_minutes=15)

    result = RuleBasedDispatch().solve(_scenario(district))

    assert result.dispatch[0].battery_soc == pytest.approx(9.0)
    assert result.dispatch[0].grid_export_kw == pytest.approx(0.0)


def test_building_milp_enforces_the_ramp_over_a_quarter_hour() -> None:
    pytest.importorskip("scipy")
    building = _building(
        (0.0, 0.0, 8.0), (0.0, 8.0, 0.0), battery=_battery(ramp=4.0), cadence=15
    )
    district = District(buildings=(building,), horizon_hours=3, timestep_minutes=15)

    result = MILPDispatch().solve(_scenario(district))

    assert result.dispatch[1].battery_charge_kw == pytest.approx(1.0)
    assert result.dispatch[2].battery_discharge_kw == pytest.approx(1.0)


@pytest.mark.parametrize("cadence", [15, 60])
def test_building_milp_cycle_budget_matches_reported_full_cycles(cadence: int) -> None:
    pytest.importorskip("scipy")
    building = _building(
        (0.0, 4.0), (4.0, 0.0), battery=_battery(cycles=1.0), cadence=cadence
    )
    district = District(
        buildings=(building,), horizon_hours=2, timestep_minutes=cadence
    )

    result = MILPDispatch().solve(_scenario(district))

    assert result.kpis.bess_cycles == pytest.approx(2 * cadence / (60 * 24))


def test_district_milp_offsets_attached_profiles_with_the_forecast() -> None:
    pytest.importorskip("pyomo.environ")
    if network_milp._find_solver() is None:
        pytest.skip("no Pyomo MILP solver available")
    district = District(buildings=(_building((7.0, 2.0), (0.0, 1.0)),), horizon_hours=1)

    result = DistrictMILP().solve(_scenario(district, offset=1))

    assert result.is_feasible
    assert result.dispatch[0].grid_import_kw == pytest.approx(1.0)


def test_district_milp_sums_stored_energy_not_soc_fractions() -> None:
    district = District(
        buildings=(
            _building((0.0,), (0.0,), battery=_battery(), name="storage-house"),
            _building((0.0,), (0.0,), name="plain-house"),
        ),
        horizon_hours=1,
    )

    result = _solve(district, "district")

    assert result.is_feasible
    assert result.dispatch[0].battery_soc == pytest.approx(5.0)


@pytest.mark.parametrize("tier", ["district", "network"])
def test_coupled_milps_export_surplus_without_counting_it_as_local_use(
    tier: _Tier,
) -> None:
    district = District(buildings=(_building((1.0,), (5.0,)),), horizon_hours=1)

    result = _solve(district, tier)

    assert result.is_feasible
    assert result.dispatch[0].grid_export_kw == pytest.approx(4.0)
    assert result.kpis.pv_curtailed_kwh == pytest.approx(0.0)
    assert result.kpis.self_consumption_pct == pytest.approx(20.0)
    assert result.kpis.self_sufficiency_pct == pytest.approx(100.0)


@pytest.mark.parametrize("tier", ["district", "network"])
@pytest.mark.parametrize("charge_kw,discharge_kw", [(1.0, 4.0), (4.0, 1.0)])
def test_coupled_milps_respect_each_battery_power_rating(
    tier: _Tier, charge_kw: float, discharge_kw: float
) -> None:
    building = _building(
        (0.0, 8.0),
        (8.0, 0.0),
        battery=_battery(charge_kw=charge_kw, discharge_kw=discharge_kw),
    )
    district = District(buildings=(building,), horizon_hours=2)

    result = _solve(district, tier)

    # Lossless storage returns to its initial SoC, so the smaller rating limits both.
    assert result.is_feasible
    assert result.dispatch[0].battery_charge_kw == pytest.approx(1.0)
    assert result.dispatch[1].battery_discharge_kw == pytest.approx(1.0)


@pytest.mark.parametrize("tier", ["district", "network"])
def test_coupled_milps_enforce_the_ramp_over_a_quarter_hour(tier: _Tier) -> None:
    building = _building(
        (0.0, 0.0, 8.0), (0.0, 8.0, 0.0), battery=_battery(ramp=4.0), cadence=15
    )
    district = District(buildings=(building,), horizon_hours=3, timestep_minutes=15)

    result = _solve(district, tier)

    assert result.is_feasible
    assert result.dispatch[1].battery_charge_kw == pytest.approx(1.0)
    assert result.dispatch[2].battery_discharge_kw == pytest.approx(1.0)


@pytest.mark.parametrize("tier", ["district", "network"])
def test_coupled_milps_prorate_daily_cycle_budget_to_the_horizon(tier: _Tier) -> None:
    building = _building(
        (0.0, 4.0), (4.0, 0.0), battery=_battery(cycles=1.0), cadence=15
    )
    district = District(buildings=(building,), horizon_hours=2, timestep_minutes=15)

    result = _solve(district, tier)

    assert result.is_feasible
    assert result.kpis.bess_cycles == pytest.approx(0.5 / 24)


@pytest.mark.parametrize("tier", ["district", "network"])
def test_coupled_milps_respect_an_explicit_zero_transformer_limit(tier: _Tier) -> None:
    building = _building((2.0,), (0.0,))
    with pytest.raises(ValidationError, match="transformer_limit_kw"):
        District(buildings=(building,), horizon_hours=1, transformer_limit_kw=0.0)
    # The schemas reject a zero limit; bypass them so the MILP must still read
    # an explicit zero as a limit rather than as unset.
    district = District(buildings=(building,), horizon_hours=1).model_copy(
        update={"transformer_limit_kw": 0.0}
    )
    if tier == "network":
        with pytest.raises(ValidationError, match="transformer_limit_kw must be > 0"):
            Network(districts=(district,), horizon_hours=1)

    result = _solve(district, tier, validate_network=False)

    assert result.is_feasible
    assert result.dispatch[0].grid_import_kw == pytest.approx(0.0)


def test_network_milp_respects_an_explicit_zero_substation_limit() -> None:
    district = District(buildings=(_building((2.0,), (0.0,)),), horizon_hours=1)
    with pytest.raises(ValidationError, match="substation_limit_kw"):
        Network(districts=(district,), horizon_hours=1, substation_limit_kw=0.0)

    # Network rejects a zero limit; bypass it so the MILP must still read an
    # explicit zero as a limit rather than as unset.
    result = _solve(district, "network", substation_limit=0.0, validate_network=False)

    assert result.is_feasible
    assert result.dispatch[0].grid_import_kw == pytest.approx(0.0)


@pytest.mark.parametrize("tier", ["district", "network"])
def test_infeasible_coupled_milp_preserves_solver_diagnosis(tier: _Tier) -> None:
    with pytest.raises(ValidationError, match="soc_initial"):
        _battery(soc_min=0.6)
    # Battery rejects soc_initial below soc_min; bypass it so the final-SoC
    # requirement (the initial 5 kWh) sits below the 6 kWh minimum.
    battery = _battery().model_copy(update={"soc_min": 0.6})
    building = _building((1.0,), (0.0,), battery=_battery()).model_copy(
        update={"battery": battery}
    )
    district = District(buildings=(building,), horizon_hours=1)

    result = _solve(district, tier)

    assert result.status == OptimisationStatus.FALLBACK
    assert result.metadata.extra_info["fallback_reason"] == (
        "solver termination: infeasible"
    )


def test_network_fallback_pads_demand_and_preserves_surplus_pv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(network_milp, "_PYOMO_AVAILABLE", False)
    district = District(buildings=(_building((2.0,), (3.0,)),), horizon_hours=2)

    result = NetworkMILP().solve(Network(districts=(district,), horizon_hours=2))

    assert result.status == OptimisationStatus.FALLBACK
    assert [step.grid_export_kw for step in result.dispatch] == pytest.approx(
        [1.0, 1.0]
    )
    assert result.kpis.pv_generation_kwh == pytest.approx(6.0)
