"""Phase 4A tests — Network model (multi-LEC distribution network).

Validates the immutable Network model: aggregates district net loads, delegates
step()/reset() to Districts, enforces substation limit, and exposes aggregate
metadata.

    pytest tests/test_network.py -v
"""

from __future__ import annotations

from ezcross_engine import Building, District, Network
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import Battery


def _battery() -> Battery:
    return Battery(
        name="bess",
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        charge_efficiency=0.95,
        discharge_efficiency=0.95,
        soc_min=0.1,
        soc_max=0.9,
        soc_initial=0.5,
    )


def _district(name: str, n_buildings: int, has_battery: bool = False) -> District:
    """Minimal district: n_buildings loads, optionally 1 BESS on building-0."""
    pv = [0.0, 0.0, 0.0, 1.0, 3.0, 5.0, 7.0, 8.0] * 3  # 24h diurnal
    buildings = []
    for i in range(n_buildings):
        bld = Building(
            name=f"{name}-building-{i}",
            energy_profile=EnergyProfile(values=tuple(2.0 for _ in range(24))),
            pv_generation=EnergyProfile(values=tuple(pv)) if i == 0 else None,
            battery=_battery() if i == 0 and has_battery else None,
        )
        buildings.append(bld)
    return District(
        name=name,
        buildings=tuple(buildings),
        grid_limit_kw=50.0,
        transformer_limit_kw=20.0,
        horizon_hours=24,
    )


def test_network_construction() -> None:
    d1 = _district("lec-1", n_buildings=2)
    d2 = _district("lec-2", n_buildings=3, has_battery=True)
    net = Network(
        name="network-test",
        districts=(d1, d2),
        substation_limit_kw=100.0,
        horizon_hours=24,
    )
    assert net.name == "network-test"
    assert net.n_districts == 2
    assert net.total_buildings == 5
    assert net.substation_limit_kw == 100.0


def test_network_aggregates_district_loads() -> None:
    d1 = _district("lec-1", n_buildings=2)  # 2×2kW load/h, building-0 has PV
    d2 = _district("lec-2", n_buildings=1)  # 1×2kW, building-0 has PV
    net = Network(name="aggregate-test", districts=(d1, d2), horizon_hours=24)
    net_load = net.net_load
    assert len(net_load) == 24
    # Hour 0 (PV=0): d1 = 2+2 = 4, d2 = 2 → 6
    assert abs(net_load[0] - 6.0) < 1e-6
    # Hour 7 (PV=8 on building-0 of each): d1 = (2-8)+2 = -4, d2 = (2-8) = -6 → -10
    assert abs(net_load[7] - (-10.0)) < 1e-6


def test_network_reset_returns_nested_soc() -> None:
    d1 = _district("lec-1", n_buildings=1, has_battery=True)
    d2 = _district("lec-2", n_buildings=2, has_battery=True)
    net = Network(districts=(d1, d2), horizon_hours=24)
    soc_state = net.reset()
    assert "lec-1" in soc_state
    assert "lec-2" in soc_state
    assert "lec-1-building-0" in soc_state["lec-1"]
    # initial SoC = 0.5 × 10 kWh = 5.0
    assert abs(soc_state["lec-1"]["lec-1-building-0"] - 5.0) < 1e-6


def test_network_step_aggregates_districts() -> None:
    d1 = _district("lec-1", n_buildings=1, has_battery=True)
    d2 = _district("lec-2", n_buildings=1, has_battery=True)
    net = Network(districts=(d1, d2), substation_limit_kw=50.0, horizon_hours=24)
    soc_state = net.reset()
    result = net.step({}, hour=0, soc_state=soc_state)
    assert result.terminated is False
    assert "lec-1" in result.info["soc_state"]  # type: ignore[operator]
    assert "lec-2" in result.info["soc_state"]  # type: ignore[operator]
    # Hour 0 (PV=0): both districts ~2 kW each → ~4 kW total import.
    assert abs(result.net_import_kw - 4.0) < 1e-6


def test_network_step_flags_substation_excess() -> None:
    d1 = _district("lec-1", n_buildings=1)
    net = Network(districts=(d1,), substation_limit_kw=1.0, horizon_hours=24)
    soc_state = net.reset()
    result = net.step({}, hour=0, soc_state=soc_state)
    # d1 load = 2 kW → exceeds 1 kW substation limit → excess 1 kW.
    excess = float(result.info["substation_excess_kw"])  # type: ignore[arg-type]
    assert excess > 0.0


def test_network_step_terminates_at_horizon() -> None:
    d1 = _district("lec-1", n_buildings=1)
    net = Network(districts=(d1,), horizon_hours=3)
    soc = net.reset()
    r0 = net.step({}, hour=0, soc_state=soc)
    assert r0.terminated is False
    r1 = net.step({}, hour=1, soc_state=r0.info["soc_state"])  # type: ignore[arg-type]
    assert r1.terminated is False
    r2 = net.step({}, hour=2, soc_state=r1.info["soc_state"])  # type: ignore[arg-type]
    assert r2.terminated is True


def test_network_summary() -> None:
    d1 = _district("lec-1", n_buildings=2, has_battery=True)
    net = Network(districts=(d1,), substation_limit_kw=100.0, horizon_hours=24)
    summary = net.summary()
    assert summary["name"] == "network"
    assert summary["n_districts"] == 1
    assert summary["total_buildings"] == 2
    assert summary["substation_limit_kw"] == 100.0
    assert summary["total_storage_kwh"] == 10.0
    assert len(summary["districts"]) == 1  # type: ignore[arg-type]
