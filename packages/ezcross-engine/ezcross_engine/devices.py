"""
Device hierarchy — energy asset physics and specifications.

Mirrors CityLearn's energy_model.py (Device → ElectricDevice → PV / Battery …)
but expressed as Pydantic v2 frozen models instead of mutable Python classes.
Each device carries only its physical parameters — no mutable state, no DB refs.

Hierarchy:
    Device (ABC base)
    ├── ElectricDevice
    │   ├── SolarPV
    │   └── EVCharger
    ├── StorageDevice
    │   └── Battery
    └── ThermalDevice
        ├── HeatPump
        └── Boiler
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


# ── Enum ─────────────────────────────────────────────────────────────────────


class DeviceType(StrEnum):
    SOLAR_PV = "SOLAR_PV"
    BATTERY = "BATTERY"
    EV_CHARGER = "EV_CHARGER"
    HEAT_PUMP = "HEAT_PUMP"
    BOILER = "BOILER"
    SOLAR_THERMAL = "SOLAR_THERMAL"
    CHP = "CHP"


# ── Base ─────────────────────────────────────────────────────────────────────


class Device(BaseModel, ABC):
    """Abstract base for all energy devices.

    All subclasses are frozen (immutable after construction). Device specs
    describe physical parameters only — operational state is tracked in
    :class:`~ezcross_engine.results.HourlyDispatch`.
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(default="", description="Human-readable label.")
    device_type: DeviceType

    @property
    @abstractmethod
    def peak_power_kw(self) -> float:
        """Rated peak power output/input in kW."""

    @abstractmethod
    def metadata(self) -> dict[str, object]:
        """Return a serialisable dict of device parameters."""


# ── Electric devices ──────────────────────────────────────────────────────────


class ElectricDevice(Device, ABC):
    """Base for devices that produce or consume electricity."""


PositiveFloat = Annotated[float, Field(gt=0)]


class SolarPV(ElectricDevice):
    """Photovoltaic system.

    Parameters follow pvlib conventions (tilt, azimuth, area × efficiency).
    """

    device_type: DeviceType = DeviceType.SOLAR_PV

    nominal_kw: PositiveFloat = Field(
        description="Nameplate DC capacity (kWp)."
    )
    tilt_deg: float = Field(
        default=30.0, ge=0.0, le=90.0, description="Panel tilt angle (degrees)."
    )
    azimuth_deg: float = Field(
        default=180.0, ge=0.0, lt=360.0, description="Panel azimuth (0=N, 180=S)."
    )
    efficiency: float = Field(
        default=0.20, gt=0.0, le=1.0, description="Panel efficiency (0–1)."
    )
    inverter_efficiency: float = Field(
        default=0.97, gt=0.0, le=1.0, description="Inverter efficiency (0–1)."
    )

    @property
    def peak_power_kw(self) -> float:
        return self.nominal_kw

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "nominal_kw": self.nominal_kw,
            "tilt_deg": self.tilt_deg,
            "azimuth_deg": self.azimuth_deg,
        }


class EVCharger(ElectricDevice):
    """Electric vehicle charger (unidirectional or V2G capable)."""

    device_type: DeviceType = DeviceType.EV_CHARGER

    max_charge_kw: PositiveFloat = Field(description="Maximum AC charging power (kW).")
    max_discharge_kw: float = Field(
        default=0.0, ge=0.0, description="V2G discharge power (kW); 0 = unidirectional."
    )
    charge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.92, gt=0.0, le=1.0)

    @property
    def peak_power_kw(self) -> float:
        return self.max_charge_kw

    @property
    def is_v2g(self) -> bool:
        return self.max_discharge_kw > 0.0

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "max_charge_kw": self.max_charge_kw,
            "is_v2g": self.is_v2g,
        }


# ── Storage devices ───────────────────────────────────────────────────────────


class StorageDevice(Device, ABC):
    """Base for devices that store energy."""

    capacity_kwh: PositiveFloat = Field(description="Usable storage capacity (kWh).")
    soc_min: float = Field(default=0.10, ge=0.0, le=1.0, description="Min SoC (0–1).")
    soc_max: float = Field(default=0.90, ge=0.0, le=1.0, description="Max SoC (0–1).")
    soc_initial: float = Field(
        default=0.50, ge=0.0, le=1.0, description="Initial SoC at horizon start (0–1)."
    )

    @property
    def usable_kwh(self) -> float:
        return self.capacity_kwh * (self.soc_max - self.soc_min)


class Battery(StorageDevice):
    """Stationary battery energy storage system (BESS)."""

    device_type: DeviceType = DeviceType.BATTERY

    max_charge_kw: PositiveFloat = Field(description="Maximum charging power (kW).")
    max_discharge_kw: PositiveFloat = Field(description="Maximum discharging power (kW).")
    charge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    discharge_efficiency: float = Field(default=0.95, gt=0.0, le=1.0)
    max_cycles_per_day: float = Field(
        default=1.0, gt=0.0, description="Calendar degradation limit (cycles/day)."
    )
    ramp_kw_per_hour: float | None = Field(
        default=None,
        description="Maximum power ramp rate (kW/h). None = unconstrained.",
    )

    @property
    def peak_power_kw(self) -> float:
        return max(self.max_charge_kw, self.max_discharge_kw)

    @property
    def c_rate(self) -> float:
        """Discharge C-rate (power / capacity)."""
        return self.max_discharge_kw / self.capacity_kwh

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "capacity_kwh": self.capacity_kwh,
            "max_charge_kw": self.max_charge_kw,
            "max_discharge_kw": self.max_discharge_kw,
            "c_rate": self.c_rate,
        }


# ── Thermal devices ───────────────────────────────────────────────────────────


class ThermalDevice(Device, ABC):
    """Base for heating/cooling devices."""

    cop: float = Field(
        default=3.5,
        gt=0.0,
        description="Coefficient of Performance (thermal output / electrical input).",
    )


class HeatPump(ThermalDevice):
    """Air-source or ground-source heat pump."""

    device_type: DeviceType = DeviceType.HEAT_PUMP

    max_thermal_kw: PositiveFloat = Field(
        description="Maximum thermal output (heating or cooling) in kW."
    )
    reversible: bool = Field(
        default=True,
        description="True if the unit can switch between heating and cooling modes.",
    )

    @property
    def peak_power_kw(self) -> float:
        return self.max_thermal_kw / self.cop

    @property
    def max_electric_kw(self) -> float:
        return self.peak_power_kw

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "max_thermal_kw": self.max_thermal_kw,
            "cop": self.cop,
            "reversible": self.reversible,
        }


class Boiler(ThermalDevice):
    """Gas or hydrogen boiler."""

    device_type: DeviceType = DeviceType.BOILER

    max_thermal_kw: PositiveFloat = Field(description="Maximum thermal output (kW).")
    fuel: str = Field(default="gas", description="Fuel type: gas | h2 | biomass.")

    @property
    def peak_power_kw(self) -> float:
        return self.max_thermal_kw

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "max_thermal_kw": self.max_thermal_kw,
            "fuel": self.fuel,
        }
