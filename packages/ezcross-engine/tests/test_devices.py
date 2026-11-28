"""Tests for Device hierarchy."""

import pytest

from ezcross_engine.devices import Battery, Boiler, DeviceType, EVCharger, HeatPump, SolarPV


class TestSolarPV:
    def test_construction(self) -> None:
        pv = SolarPV(nominal_kw=10.0)
        assert pv.device_type == DeviceType.SOLAR_PV
        assert pv.peak_power_kw == 10.0

    def test_immutable(self) -> None:
        pv = SolarPV(nominal_kw=10.0)
        with pytest.raises(Exception):
            pv.nominal_kw = 20.0  # type: ignore[misc]

    def test_metadata(self) -> None:
        pv = SolarPV(nominal_kw=5.0, tilt_deg=35.0)
        meta = pv.metadata()
        assert meta["nominal_kw"] == 5.0
        assert meta["tilt_deg"] == 35.0


class TestBattery:
    def test_c_rate(self) -> None:
        batt = Battery(capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0)
        assert batt.c_rate == pytest.approx(0.5)

    def test_usable_kwh(self) -> None:
        batt = Battery(
            capacity_kwh=10.0, max_charge_kw=5.0, max_discharge_kw=5.0,
            soc_min=0.1, soc_max=0.9,
        )
        assert batt.usable_kwh == pytest.approx(8.0)

    def test_peak_power(self) -> None:
        batt = Battery(capacity_kwh=10.0, max_charge_kw=3.0, max_discharge_kw=5.0)
        assert batt.peak_power_kw == 5.0


class TestHeatPump:
    def test_electric_power(self) -> None:
        hp = HeatPump(max_thermal_kw=10.0, cop=4.0)
        assert hp.max_electric_kw == pytest.approx(2.5)

    def test_default_reversible(self) -> None:
        hp = HeatPump(max_thermal_kw=8.0)
        assert hp.reversible is True


class TestEVCharger:
    def test_not_v2g_by_default(self) -> None:
        ev = EVCharger(max_charge_kw=7.4)
        assert ev.is_v2g is False

    def test_v2g_when_discharge_set(self) -> None:
        ev = EVCharger(max_charge_kw=7.4, max_discharge_kw=7.4)
        assert ev.is_v2g is True
