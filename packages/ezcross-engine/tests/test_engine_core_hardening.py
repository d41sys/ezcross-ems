"""Hardening & regression tests for core ezcross-engine models.

Covers: building.py, data.py, devices.py, district.py, results.py,
scenario.py, and timeseries.py.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
import pytest
import xarray as xr
from pydantic import ValidationError

from ezcross_engine.building import Building, FlexibilityBand
from ezcross_engine.data import (
    CarbonIntensity,
    EnergyProfile,
    ForecastBundle,
    PricingSchedule,
    WeatherData,
)
from ezcross_engine.devices import (
    Battery,
    Boiler,
    Device,
    DeviceType,
    ElectricDevice,
    EVCharger,
    HeatPump,
    SolarPV,
    StorageDevice,
    ThermalDevice,
)
from ezcross_engine.district import (
    District,
    StepResult,
    _prices_at,
    _profile_at,
    _step_building,
)
from ezcross_engine.results import (
    AlgorithmMetadata,
    HourlyDispatch,
    KPIs,
    OptimisationStatus,
    Solution,
)
from ezcross_engine.scenario import Scenario
from ezcross_engine.timeseries import TimeSeries

# ── Shared test helpers ──────────────────────────────────────────────────────

_BAD_NON_FINITE_AND_BOOL: tuple[Any, ...] = (
    float("nan"),
    float("inf"),
    float("-inf"),
    True,
    False,
    np.bool_(True),
    np.float64("nan"),
    np.float64("inf"),
)


def _stamps(
    n: int,
    *,
    cadence_minutes: int = 60,
    start: datetime | None = None,
) -> tuple[datetime, ...]:
    origin = start if start is not None else datetime(2024, 1, 1)
    return tuple(origin + timedelta(minutes=cadence_minutes * i) for i in range(n))


def _ts(
    values: tuple[float, ...],
    *,
    kind: str = "electric_demand",
    unit: str = "kW",
    cadence_minutes: int = 60,
    start: datetime | None = None,
) -> TimeSeries:
    return TimeSeries(
        timestamps=_stamps(len(values), cadence_minutes=cadence_minutes, start=start),
        values=values,
        unit=unit,
        cadence_minutes=cadence_minutes,
        kind=kind,
    )


def _battery(**overrides: object) -> Battery:
    params: dict[str, Any] = {
        "name": "bess-1",
        "capacity_kwh": 10.0,
        "max_charge_kw": 5.0,
        "max_discharge_kw": 5.0,
        "charge_efficiency": 0.95,
        "discharge_efficiency": 0.95,
        "soc_min": 0.1,
        "soc_max": 0.9,
        "soc_initial": 0.5,
    }
    params.update(overrides)
    return Battery(**params)


def _kpis_dict(**overrides: float) -> dict[str, float]:
    base: dict[str, float] = {
        "total_cost_eur": 12.5,
        "peak_import_kw": 4.0,
        "grid_import_kwh": 20.0,
        "grid_export_kwh": 5.0,
        "pv_generation_kwh": 15.0,
        "pv_curtailed_kwh": 0.0,
        "self_consumption_pct": 66.67,
        "self_sufficiency_pct": 40.0,
        "bess_cycles": 0.5,
        "bess_utilisation_pct": 50.0,
        "co2_kg": 9.0,
        "co2_reduction_kg": 1.2,
        "peak_reduction_pct": 10.0,
    }
    base.update(overrides)
    return base


# ── 1. devices.py ────────────────────────────────────────────────────────────


class TestDevicesHardening:
    def test_abstract_bases_cannot_be_instantiated(self) -> None:
        for base_cls in (Device, ElectricDevice, StorageDevice, ThermalDevice):
            with pytest.raises(TypeError):
                base_cls()  # type: ignore[abstract,call-arg]

    @pytest.mark.parametrize("bad", _BAD_NON_FINITE_AND_BOOL)
    def test_solar_pv_rejects_non_finite_and_bool(self, bad: object) -> None:
        with pytest.raises(ValidationError):
            SolarPV(nominal_kw=bad)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            SolarPV(nominal_kw=5.0, tilt_deg=bad)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            SolarPV(nominal_kw=5.0, azimuth_deg=bad)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            SolarPV(nominal_kw=5.0, efficiency=bad)  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            SolarPV(nominal_kw=5.0, inverter_efficiency=bad)  # type: ignore[arg-type]

    def test_solar_pv_bounds_and_device_type(self) -> None:
        pv = SolarPV(
            name="roof",
            nominal_kw=6.5,
            tilt_deg=0.0,
            azimuth_deg=0.0,
            efficiency=1.0,
            inverter_efficiency=1.0,
        )
        assert pv.peak_power_kw == 6.5
        assert pv.metadata()["type"] == DeviceType.SOLAR_PV

        for kwargs in (
            {"nominal_kw": 0.0},
            {"nominal_kw": -1.0},
            {"nominal_kw": 5.0, "tilt_deg": -0.1},
            {"nominal_kw": 5.0, "tilt_deg": 90.1},
            {"nominal_kw": 5.0, "azimuth_deg": -1.0},
            {"nominal_kw": 5.0, "azimuth_deg": 360.0},
            {"nominal_kw": 5.0, "efficiency": 0.0},
            {"nominal_kw": 5.0, "efficiency": 1.01},
            {"nominal_kw": 5.0, "inverter_efficiency": 0.0},
            {"nominal_kw": 5.0, "inverter_efficiency": 1.1},
            {"nominal_kw": 5.0, "device_type": DeviceType.BATTERY},
        ):
            with pytest.raises(ValidationError):
                SolarPV(**kwargs)

    def test_ev_charger_asymmetric_v2g_peak_power_and_validation(self) -> None:
        v2g = EVCharger(name="ev-1", max_charge_kw=7.4, max_discharge_kw=11.0)
        assert v2g.is_v2g is True
        assert v2g.peak_power_kw == 11.0
        assert v2g.metadata() == {
            "type": DeviceType.EV_CHARGER,
            "max_charge_kw": 7.4,
            "is_v2g": True,
        }

        uni = EVCharger(max_charge_kw=7.4)
        assert uni.is_v2g is False
        assert uni.peak_power_kw == 7.4

        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                EVCharger(max_charge_kw=bad)
            with pytest.raises(ValidationError):
                EVCharger(max_charge_kw=7.4, max_discharge_kw=bad)
            with pytest.raises(ValidationError):
                EVCharger(max_charge_kw=7.4, charge_efficiency=bad)
            with pytest.raises(ValidationError):
                EVCharger(max_charge_kw=7.4, discharge_efficiency=bad)

        for kwargs in (
            {"max_charge_kw": 0.0},
            {"max_charge_kw": 7.4, "max_discharge_kw": -1.0},
            {"max_charge_kw": 7.4, "charge_efficiency": 0.0},
            {"max_charge_kw": 7.4, "discharge_efficiency": 1.2},
            {"max_charge_kw": 7.4, "device_type": DeviceType.SOLAR_PV},
        ):
            with pytest.raises(ValidationError):
                EVCharger(**kwargs)

    def test_battery_soc_bounds_ramp_and_physics(self) -> None:
        b = _battery(ramp_kw_per_hour=2.5)
        assert b.usable_kwh == pytest.approx(8.0)
        assert b.c_rate == pytest.approx(0.5)
        assert b.peak_power_kw == 5.0
        assert b.metadata()["c_rate"] == pytest.approx(0.5)

        zero_band = _battery(soc_min=0.5, soc_max=0.5, soc_initial=0.5)
        assert zero_band.usable_kwh == 0.0

        # Inverted SoC bounds must fail (previously produced negative usable_kwh)
        with pytest.raises(ValidationError, match="soc_min"):
            _battery(soc_min=0.8, soc_max=0.2, soc_initial=0.5)
        # Initial SoC out of [soc_min, soc_max] must fail
        with pytest.raises(ValidationError, match="soc_initial"):
            _battery(soc_min=0.2, soc_max=0.8, soc_initial=0.1)
        with pytest.raises(ValidationError, match="soc_initial"):
            _battery(soc_min=0.2, soc_max=0.8, soc_initial=0.95)
        # Mismatched device_type must fail
        with pytest.raises(ValidationError, match="BATTERY"):
            _battery(device_type=DeviceType.EV_CHARGER)
        # Non-positive or invalid ramp_kw_per_hour must fail
        for bad_ramp in (0.0, -3.0, *_BAD_NON_FINITE_AND_BOOL):
            with pytest.raises(ValidationError):
                _battery(ramp_kw_per_hour=bad_ramp)

        for field_name in (
            "capacity_kwh",
            "max_charge_kw",
            "max_discharge_kw",
            "charge_efficiency",
            "discharge_efficiency",
            "max_cycles_per_day",
            "soc_min",
            "soc_max",
            "soc_initial",
        ):
            for bad in _BAD_NON_FINITE_AND_BOOL:
                with pytest.raises(ValidationError):
                    _battery(**{field_name: bad})

    def test_heat_pump_and_boiler_validation(self) -> None:
        hp = HeatPump(name="hp-1", max_thermal_kw=12.0, cop=3.0, reversible=False)
        assert hp.peak_power_kw == pytest.approx(4.0)
        assert hp.max_electric_kw == pytest.approx(4.0)
        assert hp.metadata() == {
            "type": DeviceType.HEAT_PUMP,
            "max_thermal_kw": 12.0,
            "cop": 3.0,
            "reversible": False,
        }

        boiler = Boiler(name="b-1", max_thermal_kw=20.0, cop=0.95, fuel="h2")
        assert boiler.peak_power_kw == 20.0
        assert boiler.metadata() == {
            "type": DeviceType.BOILER,
            "max_thermal_kw": 20.0,
            "fuel": "h2",
        }

        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                HeatPump(max_thermal_kw=bad)
            with pytest.raises(ValidationError):
                HeatPump(max_thermal_kw=10.0, cop=bad)
            with pytest.raises(ValidationError):
                Boiler(max_thermal_kw=bad)
            with pytest.raises(ValidationError):
                Boiler(max_thermal_kw=10.0, cop=bad)

        with pytest.raises(ValidationError, match="HEAT_PUMP"):
            HeatPump(max_thermal_kw=10.0, device_type=DeviceType.BOILER)
        with pytest.raises(ValidationError, match="BOILER"):
            Boiler(max_thermal_kw=10.0, device_type=DeviceType.HEAT_PUMP)
        with pytest.raises(ValidationError, match="fuel"):
            Boiler(max_thermal_kw=10.0, fuel="   ")


# ── 2. timeseries.py ─────────────────────────────────────────────────────────


class TestTimeSeriesHardening:
    @pytest.mark.parametrize("bad", _BAD_NON_FINITE_AND_BOOL)
    def test_rejects_bad_values(self, bad: object) -> None:
        with pytest.raises(ValidationError):
            TimeSeries(
                timestamps=_stamps(2),
                values=(1.0, bad),  # type: ignore[arg-type]
                unit="kW",
                cadence_minutes=60,
                kind="electric_demand",
            )

    @pytest.mark.parametrize("bad_cadence", (0, -15, True, False, np.bool_(True)))
    def test_rejects_invalid_cadence(self, bad_cadence: object) -> None:
        with pytest.raises(ValidationError):
            TimeSeries(
                timestamps=_stamps(1),
                values=(1.0,),
                unit="kW",
                cadence_minutes=bad_cadence,  # type: ignore[arg-type]
                kind="electric_demand",
            )

    def test_rejects_empty_unit_or_kind_and_mixed_timezones(self) -> None:
        with pytest.raises(ValidationError, match="equal length"):
            TimeSeries(
                timestamps=_stamps(2),
                values=(1.0,),
                unit="kW",
                cadence_minutes=60,
                kind="electric_demand",
            )
        with pytest.raises(ValidationError, match="unit"):
            _ts((1.0,), unit="  ")
        with pytest.raises(ValidationError, match="kind"):
            _ts((1.0,), kind="")

        mixed = (datetime(2024, 1, 1, 0, 0), datetime(2024, 1, 1, 1, 0, tzinfo=UTC))
        with pytest.raises(ValidationError, match="timezone"):
            TimeSeries(
                timestamps=mixed,
                values=(1.0, 2.0),
                unit="kW",
                cadence_minutes=60,
                kind="electric_demand",
            )

        # Duplicate and backward timestamps rejected
        t0 = datetime(2024, 1, 1)
        for bad_ts in ((t0, t0), (t0 + timedelta(hours=1), t0)):
            with pytest.raises(ValidationError, match="Non-uniform cadence"):
                TimeSeries(
                    timestamps=bad_ts,
                    values=(1.0, 2.0),
                    unit="kW",
                    cadence_minutes=60,
                    kind="electric_demand",
                )

    def test_from_pandas_edge_cases(self) -> None:
        # Valid single-point & empty with explicit cadence
        empty_s = pd.Series([], index=pd.DatetimeIndex([]), dtype=float)
        empty_ts = TimeSeries.from_pandas(
            empty_s, unit="kW", kind="load", cadence_minutes=15
        )
        assert empty_ts.length() == 0
        assert empty_ts.cadence_minutes == 15

        single_s = pd.Series([3.5], index=pd.DatetimeIndex([datetime(2024, 1, 1)]))
        single_ts = TimeSeries.from_pandas(single_s, unit="kW", kind="load")
        assert single_ts.cadence_minutes == 60
        assert single_ts.values == (3.5,)

        # Non-DatetimeIndex
        with pytest.raises(ValueError, match="DatetimeIndex"):
            TimeSeries.from_pandas(pd.Series([1.0, 2.0]), unit="kW", kind="load")

        # NaT in index
        nat_idx = pd.DatetimeIndex([datetime(2024, 1, 1), pd.NaT])
        with pytest.raises(ValueError, match="NaT"):
            TimeSeries.from_pandas(
                pd.Series([1.0, 2.0], index=nat_idx), unit="kW", kind="load"
            )

        # Boolean dtype & object-dtype containing bool
        idx2 = pd.date_range("2024-01-01", periods=2, freq="h")
        with pytest.raises(ValueError, match="Boolean"):
            TimeSeries.from_pandas(
                pd.Series([True, False], index=idx2), unit="kW", kind="load"
            )
        with pytest.raises(ValueError, match="Boolean"):
            TimeSeries.from_pandas(
                pd.Series([1.0, True], index=idx2, dtype=object),
                unit="kW",
                kind="load",
            )

        # Bool cadence_minutes arg
        with pytest.raises(ValueError, match="positive integer"):
            TimeSeries.from_pandas(
                pd.Series([1.0, 2.0], index=idx2),
                unit="kW",
                kind="load",
                cadence_minutes=True,
            )

        # Sub-minute / non-integer-minute / reversed cadence
        sub_min = pd.date_range("2024-01-01", periods=2, freq="30s")
        with pytest.raises(ValueError, match="positive integer number of minutes"):
            TimeSeries.from_pandas(
                pd.Series([1.0, 2.0], index=sub_min), unit="kW", kind="load"
            )
        rev_idx = pd.DatetimeIndex([datetime(2024, 1, 1, 1), datetime(2024, 1, 1, 0)])
        with pytest.raises(ValueError, match="positive integer number of minutes"):
            TimeSeries.from_pandas(
                pd.Series([1.0, 2.0], index=rev_idx), unit="kW", kind="load"
            )

        # NaN in values
        with pytest.raises(ValidationError):
            TimeSeries.from_pandas(
                pd.Series([1.0, float("nan")], index=idx2), unit="kW", kind="load"
            )

    def test_resample_hardening_and_regressions(self) -> None:
        ts15 = _ts((1.0, 2.0, 3.0, 4.0), cadence_minutes=15)

        # Same cadence no-op
        assert ts15.resample(15, method="mean") is ts15

        # Invalid cadence (0 previously raised ZeroDivisionError!)
        for bad_c in (0, -15, True, False):
            with pytest.raises(ValueError, match="positive integer"):
                ts15.resample(bad_c)

        # Unsupported method checked even on same cadence
        with pytest.raises(ValueError, match="Unsupported resample method"):
            ts15.resample(15, method="median")  # type: ignore[arg-type]

        # Single-point downsampling must preserve target cadence_minutes=30 (not 60!)
        ts_2x15 = _ts((2.0, 4.0), cadence_minutes=15)
        down_30 = ts_2x15.resample(30, method="mean")
        assert down_30.length() == 1
        assert down_30.cadence_minutes == 30
        assert down_30.values == (3.0,)

        # Downsampling with ffill on aligned bin start
        down_ffill = ts15.resample(30, method="ffill")
        assert down_ffill.cadence_minutes == 30
        assert down_ffill.values == (1.0, 3.0)

        # Empty TimeSeries resample preserves target cadence
        empty = _ts((), cadence_minutes=60)
        assert empty.resample(120, method="mean").cadence_minutes == 120
        assert empty.resample(15, method="ffill").cadence_minutes == 15
        with pytest.raises(ValueError, match="evenly divide"):
            empty.resample(40, method="ffill")
        with pytest.raises(ValueError, match="method='ffill'"):
            empty.resample(15, method="mean")

        # Non-empty upsampling errors
        ts60 = _ts((10.0, 20.0), cadence_minutes=60)
        with pytest.raises(ValueError, match="evenly divide"):
            ts60.resample(40, method="ffill")
        with pytest.raises(ValueError, match="method='ffill'"):
            ts60.resample(15, method="mean")

        # Valid upsampling via forward_fill_to
        up = ts60.forward_fill_to(30)
        assert up.cadence_minutes == 30
        assert up.values == (10.0, 10.0, 20.0, 20.0)
        assert up.timestamps[1] == datetime(2024, 1, 1, 0, 30)

    def test_aligned_to_hardening_and_boundaries(self) -> None:
        t0 = datetime(2024, 1, 1, 1, 0)
        src = _ts((10.0, 20.0), cadence_minutes=60, start=t0)

        # Exact match fast path
        assert src.aligned_to(src) is src

        # Single-point same timestamp but different cadence updates cadence_minutes!
        p_hourly = _ts((5.0,), cadence_minutes=60, start=t0)
        p_15m = _ts((0.0,), cadence_minutes=15, start=t0)
        aligned_single = p_hourly.aligned_to(p_15m)
        assert aligned_single.cadence_minutes == 15
        assert aligned_single.values == (5.0,)

        # Empty target -> returns empty with target cadence
        empty_target = _ts((), cadence_minutes=15)
        aligned_empty = src.aligned_to(empty_target)
        assert aligned_empty.length() == 0
        assert aligned_empty.cadence_minutes == 15

        # Empty source to non-empty target -> ValueError (previously IndexError!)
        empty_src = _ts((), cadence_minutes=60)
        with pytest.raises(ValueError, match="empty TimeSeries"):
            empty_src.aligned_to(src)

        # Mixed timezone awareness -> ValueError (previously TypeError!)
        utc_target = _ts(
            (1.0, 2.0), cadence_minutes=60, start=datetime(2024, 1, 1, tzinfo=UTC)
        )
        with pytest.raises(ValueError, match="timezone"):
            src.aligned_to(utc_target)

        # Before-start, in-interval, and after-end alignment
        wide_target = _ts(
            (0.0, 0.0, 0.0, 0.0, 0.0),
            cadence_minutes=60,
            start=datetime(2024, 1, 1, 0, 0),
        )
        aligned = src.aligned_to(wide_target)
        assert aligned.values == (10.0, 10.0, 20.0, 20.0, 20.0)


# ── 3. data.py ───────────────────────────────────────────────────────────────


class TestDataHardening:
    def test_energy_profile_stability_and_validation(self) -> None:
        # Catastrophic cancellation test: math.fsum preserves exact 1.0
        prof = EnergyProfile(values=(1e16, 1.0, -1e16))
        assert prof.total == 1.0
        assert prof.peak == 1e16
        assert prof.horizon_hours == 3
        ts = prof.to_timeseries(kind="electric_demand")
        assert ts.values == (1e16, 1.0, -1e16)

        empty = EnergyProfile()
        assert empty.total == 0.0
        assert empty.peak == 0.0

        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                EnergyProfile(values=(1.0, bad))
        for bad_c in (0, -60, True, False):
            with pytest.raises(ValidationError):
                EnergyProfile(values=(1.0,), cadence_minutes=bad_c)

    def test_weather_pricing_and_carbon_validation(self) -> None:
        w = WeatherData(
            temperature_c=(-5.0, 12.5),
            irradiance_wm2=(0.0, 450.0),
            wind_speed_ms=(0.0, 8.2),
        )
        assert w.horizon_hours == 2

        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                WeatherData(temperature_c=(10.0, bad))
            with pytest.raises(ValidationError):
                WeatherData(temperature_c=(10.0, 11.0), irradiance_wm2=(0.0, bad))
            with pytest.raises(ValidationError):
                WeatherData(temperature_c=(10.0, 11.0), wind_speed_ms=(0.0, bad))

        with pytest.raises(ValidationError):
            WeatherData(temperature_c=(10.0,), irradiance_wm2=(-1.0,))
        with pytest.raises(ValidationError):
            WeatherData(temperature_c=(10.0,), wind_speed_ms=(-0.5,))
        with pytest.raises(ValidationError, match="wind_speed_ms"):
            WeatherData(temperature_c=(10.0, 11.0), wind_speed_ms=(3.0,))

        # Negative market prices are valid in EU day-ahead markets
        ps = PricingSchedule(import_prices=(-0.05, 0.25), export_prices=(-0.02, 0.10))
        assert ps.horizon_hours == 2
        with pytest.raises(ValidationError, match="import_prices length"):
            PricingSchedule(import_prices=(0.1, 0.2), export_prices=(0.05,))
        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                PricingSchedule(import_prices=(bad,), export_prices=(0.1,))
            with pytest.raises(ValidationError):
                PricingSchedule(import_prices=(0.1,), export_prices=(bad,))

        ci = CarbonIntensity(values=(0.0, 0.45))
        assert ci.horizon_hours == 2
        with pytest.raises(ValidationError):
            CarbonIntensity(values=(-0.1,))
        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                CarbonIntensity(values=(bad,))

    def test_forecast_bundle_alignment_and_slicing(self) -> None:
        # Mismatched lengths MUST raise (regression for no-op _check_alignment!)
        with pytest.raises(ValidationError, match="do not align"):
            ForecastBundle(
                demand=_ts((1.0, 2.0, 3.0), kind="electric_demand"),
                pv=_ts((0.5, 0.5), kind="pv_generation"),
            )
        # Shifted timestamps MUST raise
        with pytest.raises(ValidationError, match="do not align"):
            ForecastBundle(
                demand=_ts((1.0, 2.0), kind="electric_demand"),
                pv=_ts(
                    (0.5, 0.5),
                    kind="pv_generation",
                    start=datetime(2024, 1, 2),
                ),
            )
        # Mismatched cadence on single-point same-timestamp MUST raise
        with pytest.raises(ValidationError, match="cadence_minutes"):
            ForecastBundle(
                demand=_ts((1.0,), cadence_minutes=60, kind="electric_demand"),
                pv=_ts((0.5,), cadence_minutes=15, kind="pv_generation"),
            )
        # Mismatched legacy weather/pricing length MUST raise
        with pytest.raises(ValidationError, match="weather length"):
            ForecastBundle(
                demand=_ts((1.0, 2.0), kind="electric_demand"),
                pv=_ts((0.5, 0.5), kind="pv_generation"),
                weather=WeatherData(temperature_c=(10.0,)),
            )
        with pytest.raises(ValidationError, match="pricing length"):
            ForecastBundle(
                demand=_ts((1.0, 2.0), kind="electric_demand"),
                pv=_ts((0.5, 0.5), kind="pv_generation"),
                pricing=PricingSchedule(import_prices=(0.2,), export_prices=(0.05,)),
            )

        # Legacy dict coercion via model_validate + weather + pricing
        bundle = ForecastBundle.model_validate(
            {
                "demand": (1.0, 2.0, 3.0),
                "pv_p50": (0.1, 0.2, 0.3),
                "pricing": {
                    "import_prices": (0.1, 0.2, 0.3),
                    "export_prices": (0.05, 0.06, 0.07),
                },
                "weather": {
                    "temperature_c": (10.0, 11.0, 12.0),
                    "irradiance_wm2": (0.0, 100.0, 200.0),
                    "wind_speed_ms": (2.0, 3.0, 4.0),
                },
                "carbon": CarbonIntensity(values=(0.3, 0.4, 0.5)),
            }
        )
        assert bundle.pv_p50 == (0.1, 0.2, 0.3)
        assert bundle.pv_p10 == (0.1, 0.2, 0.3)
        assert bundle.pv_p90 == (0.1, 0.2, 0.3)
        assert bundle.outdoor_temperature is not None

        # Slicing slices weather and pricing alongside TimeSeries
        sliced = bundle.slice(1, 3)
        assert sliced.horizon_hours == 2
        assert sliced.weather is not None
        assert sliced.weather.temperature_c == (11.0, 12.0)
        assert sliced.weather.irradiance_wm2 == (100.0, 200.0)
        assert sliced.weather.wind_speed_ms == (3.0, 4.0)
        assert sliced.pricing is not None
        assert sliced.pricing.import_prices == (0.2, 0.3)

        # Weather with None optional fields slices cleanly
        bundle_temp_only = ForecastBundle(
            demand=_ts((1.0, 2.0, 3.0), kind="electric_demand"),
            pv=_ts((0.0, 0.0, 0.0), kind="pv_generation"),
            weather=WeatherData(temperature_c=(5.0, 6.0, 7.0)),
        )
        assert bundle_temp_only.slice(0, 2).weather == WeatherData(
            temperature_c=(5.0, 6.0)
        )

        # Invalid slice bounds rejected
        for start, stop in ((-1, 2), (2, 1), (0, 4), (True, 2), (0, False)):
            with pytest.raises(ValueError):
                bundle.slice(start, stop)

        # Legacy coercion rejects bool, non-finite, and non-sequence values
        with pytest.raises(ValidationError):
            ForecastBundle.model_validate({"demand": (True, 2.0), "pv_p50": (0.0, 0.0)})
        with pytest.raises(ValidationError):
            ForecastBundle.model_validate(
                {"demand": (1.0, float("nan")), "pv_p50": (0.0, 0.0)}
            )
        with pytest.raises(ValidationError):
            ForecastBundle.model_validate({"demand": (1.0,), "pv_p50": "not-a-seq"})
        with pytest.raises(ValidationError):
            ForecastBundle.model_validate("not-a-dict")


# ── 4. building.py ───────────────────────────────────────────────────────────


class TestBuildingHardening:
    def test_flexibility_band_validation(self) -> None:
        band = FlexibilityBand(flex_up=(2.0, 3.0), flex_down=(1.0, 2.0))
        assert band.horizon_hours == 2

        with pytest.raises(ValidationError, match="flex_up length"):
            FlexibilityBand(flex_up=(2.0, 3.0), flex_down=(1.0,))
        with pytest.raises(ValidationError):
            FlexibilityBand(flex_up=(-1.0,), flex_down=(1.0,))
        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                FlexibilityBand(flex_up=(bad,), flex_down=(1.0,))
            with pytest.raises(ValidationError):
                FlexibilityBand(flex_up=(1.0,), flex_down=(bad,))

    def test_building_validation_and_multi_device_accounting(self) -> None:
        b = Building(
            name="hq",
            floor_area_m2=250.0,
            energy_profile=EnergyProfile(values=(2.0, 4.0, 3.0)),
            pv_generation=EnergyProfile(values=(0.0, 6.0, 1.0)),
            pv=SolarPV(name="pv-roof", nominal_kw=5.0),
            battery=_battery(
                name="bess-main",
                capacity_kwh=10.0,
                max_charge_kw=3.0,
                max_discharge_kw=4.0,
            ),
            heat_pump=HeatPump(name="hp-1", max_thermal_kw=8.0),
            extra_devices=(
                SolarPV(name="pv-carport", nominal_kw=3.0),
                _battery(
                    name="bess-aux",
                    capacity_kwh=5.0,
                    max_charge_kw=2.0,
                    max_discharge_kw=2.5,
                ),
                EVCharger(name="ev-1", max_charge_kw=7.4),
            ),
        )
        assert b.net_load == (2.0, -2.0, 2.0)
        assert b.has_storage is True
        assert b.total_pv_kw == pytest.approx(8.0)
        assert b.total_storage_kwh == pytest.approx(15.0)
        assert len(b.devices_of_type(DeviceType.SOLAR_PV)) == 2
        band = b.flexibility_band()
        assert band.flex_up == (6.5, 6.5, 6.5)
        assert band.flex_down == (5.0, 5.0, 5.0)
        summary = b.summary()
        assert summary["device_count"] == 6
        assert summary["total_pv_kw"] == pytest.approx(8.0)
        assert summary["total_storage_kwh"] == pytest.approx(15.0)

        # Building without battery or with zero-usable battery -> zero flex band
        no_bess = Building(energy_profile=EnergyProfile(values=(1.0, 2.0)))
        assert no_bess.net_load == (1.0, 2.0)
        assert no_bess.has_storage is False
        assert no_bess.flexibility_band() == FlexibilityBand(
            flex_up=(0.0, 0.0), flex_down=(0.0, 0.0)
        )
        zero_bess = Building(
            energy_profile=EnergyProfile(values=(1.0, 2.0)),
            battery=_battery(soc_min=0.5, soc_max=0.5, soc_initial=0.5),
        )
        assert zero_bess.flexibility_band() == FlexibilityBand(
            flex_up=(0.0, 0.0), flex_down=(0.0, 0.0)
        )

        # Multiple unnamed (default name="") devices are allowed
        unnamed = Building(
            energy_profile=EnergyProfile(values=(1.0,)),
            pv=SolarPV(nominal_kw=3.0),
            battery=_battery(name=""),
        )
        assert len(unnamed.all_devices) == 2

        # Rejects empty/whitespace name
        with pytest.raises(ValidationError, match="Building name"):
            Building(name="   ", energy_profile=EnergyProfile(values=(1.0,)))

        # Rejects invalid floor_area_m2
        for bad in (0.0, -50.0, *_BAD_NON_FINITE_AND_BOOL):
            with pytest.raises(ValidationError):
                Building(floor_area_m2=bad, energy_profile=EnergyProfile(values=(1.0,)))

        # Rejects pv_generation length mismatch (regression for silent zip truncation!)
        with pytest.raises(ValidationError, match="pv_generation length"):
            Building(
                energy_profile=EnergyProfile(values=(1.0, 2.0, 3.0)),
                pv_generation=EnergyProfile(values=(0.5, 0.5)),
            )

        # Rejects pv_generation cadence mismatch
        with pytest.raises(ValidationError, match="cadence_minutes"):
            Building(
                energy_profile=EnergyProfile(values=(1.0, 2.0), cadence_minutes=60),
                pv_generation=EnergyProfile(values=(0.5, 0.5), cadence_minutes=15),
            )

        # Rejects duplicate non-empty device names
        with pytest.raises(ValidationError, match="Duplicate device name"):
            Building(
                energy_profile=EnergyProfile(values=(1.0,)),
                pv=SolarPV(name="asset-1", nominal_kw=3.0),
                battery=_battery(name="asset-1"),
            )


# ── 5. district.py ───────────────────────────────────────────────────────────


class TestDistrictHardening:
    def test_district_construction_validation(self) -> None:
        b1 = Building(name="h1", energy_profile=EnergyProfile(values=(2.0, 3.0)))
        b2 = Building(name="h2", energy_profile=EnergyProfile(values=(1.0, 1.5)))

        # Empty buildings rejected
        with pytest.raises(ValidationError):
            District(buildings=())

        # Empty/whitespace district name rejected
        with pytest.raises(ValidationError, match="District name"):
            District(name="  ", buildings=(b1,))

        # Duplicate building names rejected
        with pytest.raises(ValidationError, match="Duplicate building name"):
            District(buildings=(b1, b1))

        # Mismatched building profile lengths rejected (regression for zip truncation!)
        b_short = Building(name="short", energy_profile=EnergyProfile(values=(1.0,)))
        with pytest.raises(ValidationError, match="profile length"):
            District(buildings=(b1, b_short))

        # Invalid limits / horizon / timestep rejected
        for bad in (0.0, -10.0, *_BAD_NON_FINITE_AND_BOOL):
            with pytest.raises(ValidationError):
                District(buildings=(b1,), grid_limit_kw=bad)
            with pytest.raises(ValidationError):
                District(buildings=(b1,), transformer_limit_kw=bad)
        for bad_int in (0, -1, True, False):
            with pytest.raises(ValidationError):
                District(buildings=(b1,), horizon_hours=bad_int)
            with pytest.raises(ValidationError):
                District(buildings=(b1,), timestep_minutes=bad_int)

        d = District(buildings=(b1, b2), horizon_hours=2, transformer_limit_kw=10.0)
        assert d.n_buildings == 2
        assert d.net_load == (3.0, 4.5)
        assert d.peak_net_load_kw == 4.5
        summary = d.summary()
        assert summary["n_buildings"] == 2
        assert summary["peak_net_load_kw"] == 4.5

    def test_profile_at_and_prices_at_edge_cases(self) -> None:
        assert _profile_at((), 0) == 0.0
        assert _profile_at((1.0, 2.0), 5) == 2.0
        with pytest.raises(ValueError, match="integer"):
            _profile_at((1.0,), True)

        assert _prices_at(None, 0) == (0.25, 0.08)
        fc = ForecastBundle(
            demand=_ts((1.0, 2.0), kind="electric_demand"),
            pv=_ts((0.0, 0.0), kind="pv_generation"),
            price=_ts((0.30, 0.40), kind="price", unit="EUR/kWh"),
            pricing_export=_ts((0.06, 0.07), kind="export_price", unit="EUR/kWh"),
        )
        assert _prices_at(fc, 1) == (0.40, 0.07)

    def test_step_building_physics_and_validation(self) -> None:
        bess = _battery(
            capacity_kwh=10.0,
            max_charge_kw=4.0,
            max_discharge_kw=4.0,
            charge_efficiency=0.8,
            discharge_efficiency=0.8,
            soc_min=0.2,
            soc_max=0.8,
            soc_initial=0.5,
        )

        # Charge limited by SoC ceiling room / efficiency
        step_ch = _step_building(
            battery=bess,
            soc_kwh=7.6,  # room = 0.4 kWh -> max_by_room = 0.4 / (1 * 0.8) = 0.5 kW
            setpoint_kw=4.0,
            demand_kw=2.0,
            pv_kw=0.5,
            dt_hours=1.0,
        )
        assert step_ch.charge_kw == pytest.approx(0.5)
        assert step_ch.soc_kwh == pytest.approx(8.0)
        assert step_ch.net_kw == pytest.approx(2.0 - 0.5 + 0.5)

        # Discharge limited by available SoC * efficiency
        step_dis = _step_building(
            battery=bess,
            soc_kwh=2.5,  # avail = 0.5 kWh -> max_by_avail = 0.5 * 0.8 = 0.4 kW
            setpoint_kw=-4.0,
            demand_kw=2.0,
            pv_kw=0.0,
            dt_hours=1.0,
        )
        assert step_dis.discharge_kw == pytest.approx(0.4)
        assert step_dis.soc_kwh == pytest.approx(2.0)

        # Tiny float tolerance within 1e-9 of bounds is clamped cleanly
        step_tol = _step_building(
            battery=bess,
            soc_kwh=2.0 - 1e-12,
            setpoint_kw=0.0,
            demand_kw=1.0,
            pv_kw=0.0,
            dt_hours=1.0,
        )
        assert step_tol.soc_kwh == pytest.approx(2.0)

        # Out-of-bounds SoC rejected (prevents free energy creation!)
        with pytest.raises(ValueError, match="outside allowed battery bounds"):
            _step_building(
                battery=bess,
                soc_kwh=0.0,
                setpoint_kw=0.0,
                demand_kw=1.0,
                pv_kw=0.0,
                dt_hours=1.0,
            )

        # Invalid dt_hours and non-finite/bool/non-numeric inputs rejected
        for bad_dt in (0.0, -1.0, *_BAD_NON_FINITE_AND_BOOL):
            with pytest.raises(ValueError):
                _step_building(
                    battery=bess,
                    soc_kwh=5.0,
                    setpoint_kw=0.0,
                    demand_kw=1.0,
                    pv_kw=0.0,
                    dt_hours=bad_dt,
                )
        for bad in (*_BAD_NON_FINITE_AND_BOOL, "bad"):
            with pytest.raises(ValueError):
                _step_building(
                    battery=bess,
                    soc_kwh=5.0,
                    setpoint_kw=bad,
                    demand_kw=1.0,
                    pv_kw=0.0,
                    dt_hours=1.0,
                )

    def test_district_step_kirchhoff_invariants_and_isolation(self) -> None:
        b1 = Building(
            name="h1",
            energy_profile=EnergyProfile(values=(10.0, 1.0)),
            pv_generation=EnergyProfile(values=(0.0, 15.0)),
            battery=_battery(name="b1"),
        )
        b2 = Building(
            name="h2",
            energy_profile=EnergyProfile(values=(5.0, 1.0)),
        )
        district = District(
            name="lec",
            buildings=(b1, b2),
            grid_limit_kw=8.0,
            transformer_limit_kw=6.0,
            horizon_hours=2,
        )

        # Missing soc_state entry for battery building initializes from soc_initial
        res0 = district.step({}, hour=0, soc_state={})
        assert isinstance(res0, StepResult)
        assert res0.terminated is False
        # Demand = 15 kW, grid_limit = 8 kW -> import = 8, unmet = 7, tx_excess = 2
        assert res0.info["import_kw"] == pytest.approx(8.0)
        assert res0.info["unmet_kw"] == pytest.approx(7.0)
        assert res0.info["transformer_excess_kw"] == pytest.approx(2.0)
        # Kirchhoff: import - export + unmet - curtailed == district_net
        assert (
            float(res0.info["import_kw"])  # type: ignore[arg-type]
            - float(res0.info["export_kw"])  # type: ignore[arg-type]
            + float(res0.info["unmet_kw"])  # type: ignore[arg-type]
            - float(res0.info["curtailed_kw"])  # type: ignore[arg-type]
        ) == pytest.approx(15.0)

        # Hour 1: net = (1 - 15) + 1 = -13 kW -> export=8, curtailed=5, tx_excess=2
        soc_in = district.reset()
        soc_copy = dict(soc_in)
        res1 = district.step({"h1": 0.0}, hour=1, soc_state=soc_in)
        assert soc_in == soc_copy  # mutation isolation
        assert res1.terminated is True
        assert res1.info["export_kw"] == pytest.approx(8.0)
        assert res1.info["curtailed_kw"] == pytest.approx(5.0)
        assert res1.info["transformer_excess_kw"] == pytest.approx(2.0)
        assert (
            float(res1.info["import_kw"])  # type: ignore[arg-type]
            - float(res1.info["export_kw"])  # type: ignore[arg-type]
            + float(res1.info["unmet_kw"])  # type: ignore[arg-type]
            - float(res1.info["curtailed_kw"])  # type: ignore[arg-type]
        ) == pytest.approx(-13.0)

        # Invalid hour, actions, or soc_state rejected
        for bad_hour in (-1, True, False):
            with pytest.raises(ValueError):
                district.step({}, hour=bad_hour, soc_state=soc_in)
        for bad_val in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValueError):
                district.step({"h1": bad_val}, hour=0, soc_state=soc_in)
            with pytest.raises(ValueError):
                district.step({}, hour=0, soc_state={"h1": bad_val})


# ── 6. scenario.py ───────────────────────────────────────────────────────────


class TestScenarioHardening:
    def test_scenario_validation_and_slicing(self) -> None:
        b = Building(energy_profile=EnergyProfile(values=(1.0, 2.0, 3.0)))
        d = District(buildings=(b,), horizon_hours=3)
        fc = ForecastBundle(
            demand=_ts((1.0, 2.0, 3.0), kind="electric_demand"),
            pv=_ts((0.0, 0.5, 1.0), kind="pv_generation"),
        )

        sc = Scenario(
            name="valid-sc",
            district=d,
            forecasts=fc,
            horizon_hours=2,
            start_offset_hours=1,
            runtime_cadence_minutes=60,
            overrides={"alpha": 0.5},
        )
        sliced = sc.slice_forecasts()
        assert sliced.demand.values == (2.0, 3.0)

        with pytest.raises(ValidationError, match="Scenario name"):
            Scenario(name="  ", district=d, forecasts=fc, horizon_hours=2)
        with pytest.raises(ValidationError, match="exceeds available forecast data"):
            Scenario(
                name="too-long",
                district=d,
                forecasts=fc,
                horizon_hours=3,
                start_offset_hours=1,
            )

        for bad_h in (0, 8761, True, False):
            with pytest.raises(ValidationError):
                Scenario(name="s", district=d, forecasts=fc, horizon_hours=bad_h)
        for bad_off in (-1, True, False):
            with pytest.raises(ValidationError):
                Scenario(
                    name="s",
                    district=d,
                    forecasts=fc,
                    horizon_hours=2,
                    start_offset_hours=bad_off,
                )
        for bad_cad in (0, -15, True, False):
            with pytest.raises(ValidationError):
                Scenario(
                    name="s",
                    district=d,
                    forecasts=fc,
                    horizon_hours=2,
                    runtime_cadence_minutes=bad_cad,
                )
        for bad_ov in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                Scenario(
                    name="s",
                    district=d,
                    forecasts=fc,
                    horizon_hours=2,
                    overrides={"k": bad_ov},
                )


# ── 7. results.py ────────────────────────────────────────────────────────────


class TestResultsHardening:
    def test_hourly_dispatch_pv_curtailed_physics_and_validation(self) -> None:
        # Case 1 (regression!): PV surplus exported -> 0 kW curtailed (was 10 kW!)
        d_export = HourlyDispatch(
            hour=12,
            pv_kw=10.0,
            demand_kw=2.0,
            battery_charge_kw=3.0,
            battery_discharge_kw=0.0,
            grid_import_kw=0.0,
            grid_export_kw=5.0,
            battery_soc=8.0,
        )
        assert d_export.net_import_kw == -5.0
        assert d_export.pv_curtailed_kw == pytest.approx(0.0)

        # Case 2: PV surplus partially curtailed (10 - (2+3+2) = 3 kW)
        d_curt = HourlyDispatch(
            hour=13,
            pv_kw=10.0,
            demand_kw=2.0,
            battery_charge_kw=3.0,
            battery_discharge_kw=0.0,
            grid_import_kw=0.0,
            grid_export_kw=2.0,
            battery_soc=8.0,
        )
        assert d_curt.pv_curtailed_kw == pytest.approx(3.0)

        # Case 3: PV + grid import serve demand -> 0 curtailment
        d_imp = HourlyDispatch(
            hour=18,
            pv_kw=2.0,
            demand_kw=5.0,
            battery_charge_kw=0.0,
            battery_discharge_kw=0.0,
            grid_import_kw=3.0,
            grid_export_kw=0.0,
            battery_soc=5.0,
        )
        assert d_imp.net_import_kw == 3.0
        assert d_imp.pv_curtailed_kw == pytest.approx(0.0)

        # Rejects bool / NaN / ±Inf / negative on all numeric fields
        for bad in (-1, True, False):
            with pytest.raises(ValidationError):
                HourlyDispatch(
                    hour=bad,
                    pv_kw=0.0,
                    battery_charge_kw=0.0,
                    battery_discharge_kw=0.0,
                    grid_import_kw=0.0,
                    grid_export_kw=0.0,
                    battery_soc=0.0,
                    demand_kw=0.0,
                )
        for field_name in (
            "pv_kw",
            "battery_charge_kw",
            "battery_discharge_kw",
            "grid_import_kw",
            "grid_export_kw",
            "battery_soc",
            "demand_kw",
        ):
            base: dict[str, Any] = {
                "hour": 0,
                "pv_kw": 0.0,
                "battery_charge_kw": 0.0,
                "battery_discharge_kw": 0.0,
                "grid_import_kw": 0.0,
                "grid_export_kw": 0.0,
                "battery_soc": 0.0,
                "demand_kw": 0.0,
            }
            for bad in (-0.1, *_BAD_NON_FINITE_AND_BOOL):
                with pytest.raises(ValidationError):
                    HourlyDispatch(**{**base, field_name: bad})

    def test_kpis_validation(self) -> None:
        # Negative net cost / co2_reduction / peak_reduction are allowed
        k = KPIs(
            **_kpis_dict(
                total_cost_eur=-4.2,
                co2_reduction_kg=-1.0,
                peak_reduction_pct=-5.0,
            )
        )
        assert k.total_cost_eur == -4.2

        # Physically non-negative fields reject negative values
        for field_name in (
            "peak_import_kw",
            "grid_import_kwh",
            "grid_export_kwh",
            "pv_generation_kwh",
            "pv_curtailed_kwh",
            "bess_cycles",
            "co2_kg",
        ):
            with pytest.raises(ValidationError):
                KPIs(**_kpis_dict(**{field_name: -0.01}))

        # Percentage fields reject <0 and >100
        for pct_field in (
            "self_consumption_pct",
            "self_sufficiency_pct",
            "bess_utilisation_pct",
        ):
            with pytest.raises(ValidationError):
                KPIs(**_kpis_dict(**{pct_field: -0.1}))
            with pytest.raises(ValidationError):
                KPIs(**_kpis_dict(**{pct_field: 100.1}))

        # All fields reject bool / NaN / ±Inf
        for field_name in _kpis_dict():
            for bad in _BAD_NON_FINITE_AND_BOOL:
                with pytest.raises(ValidationError):
                    KPIs(**{**_kpis_dict(), field_name: bad})

    def test_algorithm_metadata_and_solution_hardening(self) -> None:
        with pytest.raises(ValidationError, match="AlgorithmMetadata name"):
            AlgorithmMetadata(name="   ")

        meta = AlgorithmMetadata(name="test_algo", extra_info={"solve_time_s": 0.25})
        sol_opt = Solution(
            status=OptimisationStatus.OPTIMAL,
            sequences=xr.Dataset(
                data_vars={"grid_import_kw": ("time", [2.0, 3.0])},
                coords={"time": [0, 1]},
            ),
            scalars=_kpis_dict(),
            metadata=meta,
        )
        assert sol_opt.is_feasible is True
        assert sol_opt.algorithm == "test_algo"
        assert sol_opt.solve_time_s == pytest.approx(0.25)
        assert sol_opt.kpis.grid_import_kwh == 20.0
        # Missing grid_export_kw defaults to 0.0 instead of raising KeyError!
        dispatch = sol_opt.dispatch
        assert len(dispatch) == 2
        assert dispatch[0].grid_import_kw == 2.0
        assert dispatch[0].grid_export_kw == 0.0

        # Non-empty time coord but missing grid_import_kw -> empty dispatch
        sol_no_imp = Solution(
            status=OptimisationStatus.FEASIBLE,
            sequences=xr.Dataset(
                data_vars={"pv_kw": ("time", [1.0, 2.0])},
                coords={"time": [0, 1]},
            ),
            scalars=_kpis_dict(),
            metadata=AlgorithmMetadata(name="no_imp"),
        )
        assert sol_no_imp.dispatch == ()

        # Empty dataset -> empty dispatch
        sol_empty = Solution(
            status=OptimisationStatus.INFEASIBLE,
            sequences=xr.Dataset(),
            scalars=_kpis_dict(),
            metadata=AlgorithmMetadata(name="empty", extra_info={"solve_time_s": None}),
        )
        assert sol_empty.is_feasible is False
        assert sol_empty.horizon_hours == 0
        assert sol_empty.solve_time_s == 0.0
        assert sol_empty.dispatch == ()

        # 2D sequence raises clear ValueError
        sol_2d = Solution(
            status=OptimisationStatus.FEASIBLE,
            sequences=xr.Dataset(
                data_vars={"grid_import_kw": (("time", "building"), [[1.0], [2.0]])},
                coords={"time": [0, 1], "building": ["b1"]},
            ),
            scalars=_kpis_dict(),
            metadata=AlgorithmMetadata(name="bad_shape"),
        )
        with pytest.raises(ValueError, match="expected 1D length"):
            _ = sol_2d.dispatch

        # Invalid solve_time_s rejected
        for bad_time in (-0.1, float("nan"), float("inf"), True, "fast"):
            sol_bad_t = Solution(
                status=OptimisationStatus.OPTIMAL,
                sequences=xr.Dataset(),
                scalars=_kpis_dict(),
                metadata=AlgorithmMetadata(
                    name="bad_t", extra_info={"solve_time_s": bad_time}
                ),
            )
            with pytest.raises(ValueError, match="solve_time_s"):
                _ = sol_bad_t.solve_time_s

        # Non-finite or bool in Solution.scalars rejected
        for bad in _BAD_NON_FINITE_AND_BOOL:
            with pytest.raises(ValidationError):
                Solution(
                    status=OptimisationStatus.OPTIMAL,
                    sequences=xr.Dataset(),
                    scalars={"total_cost_eur": bad},
                    metadata=meta,
                )

        # Ensure math.isfinite holds on all valid KPIs
        assert all(math.isfinite(v) for v in sol_opt.scalars.values())


class TestRound18TimeSeriesRegressions:
    """Regressions for Round 18: offset ffill downsampling and DST elapsed deltas."""

    def test_ffill_downsampling_with_quarter_hour_offset_has_no_leading_nan(
        self,
    ) -> None:
        from datetime import UTC

        start = datetime(2024, 1, 1, 0, 15, tzinfo=UTC)
        stamps = tuple(start + timedelta(minutes=15 * i) for i in range(8))
        ts = TimeSeries(
            timestamps=stamps,
            values=(1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0),
            unit="kW",
            cadence_minutes=15,
            kind="load",
        )
        down = ts.resample(60, method="ffill")
        assert down.cadence_minutes == 60
        assert down.length() == 2
        assert down.timestamps[0] == start
        assert all(math.isfinite(v) for v in down.values)

    def test_dst_spring_forward_and_fall_back_consistency_and_upsampling(
        self,
    ) -> None:
        from datetime import UTC
        from zoneinfo import ZoneInfo

        ams = ZoneInfo("Europe/Amsterdam")

        # Spring forward: 00:00..03:00 UTC -> local 01:00+01, 03:00+02, 04:00+02
        spring_utc = [datetime(2024, 3, 31, h, 0, tzinfo=UTC) for h in range(4)]
        spring_ams = tuple(t.astimezone(ams) for t in spring_utc)
        ts_spring = TimeSeries(
            timestamps=spring_ams,
            values=(10.0, 20.0, 30.0, 40.0),
            unit="kW",
            cadence_minutes=60,
            kind="load",
        )
        up_spring = ts_spring.resample(15, method="ffill")
        assert up_spring.length() == 16
        assert up_spring.cadence_minutes == 15

        # Fall back: 00:00..03:00 UTC -> local 02:00+02, 02:00+01, 03:00+01, 04:00+01
        fall_utc = [datetime(2024, 10, 27, h, 0, tzinfo=UTC) for h in range(4)]
        fall_ams = tuple(t.astimezone(ams) for t in fall_utc)
        ts_fall = TimeSeries(
            timestamps=fall_ams,
            values=(1.0, 2.0, 3.0, 4.0),
            unit="kW",
            cadence_minutes=60,
            kind="load",
        )
        up_fall = ts_fall.resample(15, method="ffill")
        assert up_fall.length() == 16
        assert up_fall.cadence_minutes == 15
        # Alignment across fall-back distinguishes fold=0 (+02) from fold=1 (+01)
        aligned = ts_fall.aligned_to(up_fall)
        assert aligned.values[:4] == (1.0, 1.0, 1.0, 1.0)
        assert aligned.values[4:8] == (2.0, 2.0, 2.0, 2.0)
