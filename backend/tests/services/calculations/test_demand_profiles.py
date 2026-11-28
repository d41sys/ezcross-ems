"""Tests for 8,760h demand profile calculation modules."""

from app.services.calculations.demand_cooling import generate_cooling_profile
from app.services.calculations.demand_dhw import generate_dhw_profile
from app.services.calculations.demand_electricity import generate_electricity_profile
from app.services.calculations.demand_emobility import generate_emobility_profile
from app.services.calculations.demand_heating import generate_heating_profile
from app.services.calculations.outdoor_temperature import generate_temperature_profile

# ─── Temperature ──────────────────────────────────────────────────────────────


class TestTemperatureProfile:
    def test_length_8760(self) -> None:
        temps = generate_temperature_profile("NL")
        assert len(temps) == 8760

    def test_nl_range(self) -> None:
        temps = generate_temperature_profile("NL")
        assert min(temps) >= -10.0
        assert max(temps) <= 30.0

    def test_se_colder_than_nl(self) -> None:
        nl = generate_temperature_profile("NL")
        se = generate_temperature_profile("SE")
        assert sum(se) < sum(nl)

    def test_be_warmer_than_nl(self) -> None:
        nl = generate_temperature_profile("NL")
        be = generate_temperature_profile("BE")
        assert sum(be) > sum(nl)

    def test_summer_warmer_than_winter(self) -> None:
        temps = generate_temperature_profile("NL")
        # January = hours 0-743, July = hours 4344-5087
        jan_avg = sum(temps[0:744]) / 744
        jul_avg = sum(temps[4344:5088]) / 744
        assert jul_avg > jan_avg

    def test_fallback_unknown_country(self) -> None:
        """Unknown country falls back to NL params."""
        nl = generate_temperature_profile("NL")
        unknown = generate_temperature_profile("XX")
        assert unknown == nl


# ─── Heating ──────────────────────────────────────────────────────────────────


class TestHeatingProfile:
    def test_length_8760(self) -> None:
        temps = generate_temperature_profile("NL")
        heating = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
        assert len(heating) == 8760

    def test_all_non_negative(self) -> None:
        temps = generate_temperature_profile("NL")
        heating = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
        assert all(v >= 0 for v in heating)

    def test_zero_when_warm(self) -> None:
        """No heating demand when outdoor > setpoint."""
        hot_temps = [25.0] * 8760
        heating = generate_heating_profile(hot_temps, "RESIDENTIAL", 1000.0)
        assert sum(heating) == 0.0

    def test_scales_with_area(self) -> None:
        temps = generate_temperature_profile("NL")
        h1000 = sum(generate_heating_profile(temps, "RESIDENTIAL", 1000.0))
        h2000 = sum(generate_heating_profile(temps, "RESIDENTIAL", 2000.0))
        assert abs(h2000 - 2 * h1000) < 0.1

    def test_winter_peak_higher_than_summer(self) -> None:
        temps = generate_temperature_profile("NL")
        heating = generate_heating_profile(temps, "RESIDENTIAL", 1000.0)
        jan_sum = sum(heating[0:744])
        jul_sum = sum(heating[4344:5088])
        assert jan_sum > jul_sum

    def test_office_higher_loss_than_residential(self) -> None:
        temps = generate_temperature_profile("NL")
        res = sum(generate_heating_profile(temps, "RESIDENTIAL", 1000.0))
        off = sum(generate_heating_profile(temps, "OFFICE", 1000.0))
        assert off > res


# ─── Cooling ──────────────────────────────────────────────────────────────────


class TestCoolingProfile:
    def test_length_8760(self) -> None:
        temps = generate_temperature_profile("NL")
        cooling = generate_cooling_profile(temps, "OFFICE", 500.0)
        assert len(cooling) == 8760

    def test_all_non_negative(self) -> None:
        temps = generate_temperature_profile("NL")
        cooling = generate_cooling_profile(temps, "OFFICE", 500.0)
        assert all(v >= 0 for v in cooling)

    def test_zero_in_cold_climate(self) -> None:
        """No cooling when all temps below threshold."""
        cold_temps = [10.0] * 8760
        cooling = generate_cooling_profile(cold_temps, "OFFICE", 1000.0)
        assert sum(cooling) == 0.0

    def test_summer_peak(self) -> None:
        temps = generate_temperature_profile("NL")
        cooling = generate_cooling_profile(temps, "OFFICE", 1000.0)
        jul_sum = sum(cooling[4344:5088])
        jan_sum = sum(cooling[0:744])
        assert jul_sum > jan_sum


# ─── Electricity ──────────────────────────────────────────────────────────────


class TestElectricityProfile:
    def test_length_8760(self) -> None:
        elec = generate_electricity_profile("OFFICE", 1000.0)
        assert len(elec) == 8760

    def test_all_positive(self) -> None:
        elec = generate_electricity_profile("RESIDENTIAL", 500.0)
        assert all(v > 0 for v in elec)

    def test_scales_with_area(self) -> None:
        e1 = sum(generate_electricity_profile("OFFICE", 1000.0))
        e2 = sum(generate_electricity_profile("OFFICE", 2000.0))
        assert abs(e2 - 2 * e1) < 1.0

    def test_office_higher_than_warehouse(self) -> None:
        off = sum(generate_electricity_profile("OFFICE", 1000.0))
        wh = sum(generate_electricity_profile("WAREHOUSE", 1000.0))
        assert off > wh

    def test_daytime_higher_than_night(self) -> None:
        """Office demand: daytime (8-18) > nighttime (0-6)."""
        elec = generate_electricity_profile("OFFICE", 1000.0)
        # Average weekday pattern (first 5 days)
        day_demand = sum(elec[h] for h in range(8, 18)) / 10
        night_demand = sum(elec[h] for h in range(0, 6)) / 6
        assert day_demand > night_demand


# ─── DHW ──────────────────────────────────────────────────────────────────────


class TestDHWProfile:
    def test_length_8760(self) -> None:
        dhw = generate_dhw_profile("RESIDENTIAL", 1000.0)
        assert len(dhw) == 8760

    def test_all_non_negative(self) -> None:
        dhw = generate_dhw_profile("RESIDENTIAL", 500.0)
        assert all(v >= 0 for v in dhw)

    def test_scales_with_area(self) -> None:
        d1 = sum(generate_dhw_profile("HOTEL", 1000.0))
        d2 = sum(generate_dhw_profile("HOTEL", 2000.0))
        assert abs(d2 - 2 * d1) < 1.0

    def test_hotel_higher_than_warehouse(self) -> None:
        hotel = sum(generate_dhw_profile("HOTEL", 1000.0))
        wh = sum(generate_dhw_profile("WAREHOUSE", 1000.0))
        assert hotel > wh


# ─── E-mobility ───────────────────────────────────────────────────────────────


class TestEmobilityProfile:
    def test_length_8760(self) -> None:
        ev = generate_emobility_profile(10, 22.0)
        assert len(ev) == 8760

    def test_all_non_negative(self) -> None:
        ev = generate_emobility_profile(5, 7.4)
        assert all(v >= 0 for v in ev)

    def test_scales_with_chargers(self) -> None:
        ev1 = sum(generate_emobility_profile(1, 22.0))
        ev5 = sum(generate_emobility_profile(5, 22.0))
        assert abs(ev5 - 5 * ev1) < 0.1

    def test_evening_higher_than_midday(self) -> None:
        ev = generate_emobility_profile(10, 22.0)
        # Evening hours (18-23) vs midday (10-14)
        evening = sum(ev[18:24])
        midday = sum(ev[10:14])
        assert evening > midday
