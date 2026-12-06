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

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _reject_bool(value: object) -> object:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError("Boolean value is not allowed for a numeric field")
    return value


PositiveFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(gt=0.0, allow_inf_nan=False)
]
NonNegativeFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, allow_inf_nan=False)
]
EfficiencyFloat = Annotated[
    float, BeforeValidator(_reject_bool), Field(gt=0.0, le=1.0, allow_inf_nan=False)
]
UnitFraction = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, le=1.0, allow_inf_nan=False)
]
TiltDeg = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, le=90.0, allow_inf_nan=False)
]
AzimuthDeg = Annotated[
    float, BeforeValidator(_reject_bool), Field(ge=0.0, lt=360.0, allow_inf_nan=False)
]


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


class SolarPV(ElectricDevice):
    """Photovoltaic system.

    Parameters follow pvlib conventions (tilt, azimuth, area × efficiency).
    """

    device_type: DeviceType = DeviceType.SOLAR_PV

    nominal_kw: PositiveFloat = Field(description="Nameplate DC capacity (kWp).")
    tilt_deg: TiltDeg = Field(default=30.0, description="Panel tilt angle (degrees).")
    azimuth_deg: AzimuthDeg = Field(
        default=180.0, description="Panel azimuth (0=N, 180=S)."
    )
    efficiency: EfficiencyFloat = Field(
        default=0.20, description="Panel efficiency (0–1)."
    )
    inverter_efficiency: EfficiencyFloat = Field(
        default=0.97, description="Inverter efficiency (0–1)."
    )

    @model_validator(mode="after")
    def _validate_device_type(self) -> SolarPV:
        if self.device_type != DeviceType.SOLAR_PV:
            raise ValueError(
                f"SolarPV device_type must be SOLAR_PV, got {self.device_type}"
            )
        return self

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
    max_discharge_kw: NonNegativeFloat = Field(
        default=0.0, description="V2G discharge power (kW); 0 = unidirectional."
    )
    charge_efficiency: EfficiencyFloat = Field(default=0.92)
    discharge_efficiency: EfficiencyFloat = Field(default=0.92)

    @model_validator(mode="after")
    def _validate_device_type(self) -> EVCharger:
        if self.device_type != DeviceType.EV_CHARGER:
            raise ValueError(
                f"EVCharger device_type must be EV_CHARGER, got {self.device_type}"
            )
        return self

    @property
    def peak_power_kw(self) -> float:
        return max(self.max_charge_kw, self.max_discharge_kw)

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
    soc_min: UnitFraction = Field(default=0.10, description="Min SoC (0–1).")
    soc_max: UnitFraction = Field(default=0.90, description="Max SoC (0–1).")
    soc_initial: UnitFraction = Field(
        default=0.50, description="Initial SoC at horizon start (0–1)."
    )

    @model_validator(mode="after")
    def _validate_soc_bounds(self) -> StorageDevice:
        if self.soc_min > self.soc_max:
            raise ValueError(
                f"soc_min ({self.soc_min}) must be <= soc_max ({self.soc_max})"
            )
        if not (self.soc_min <= self.soc_initial <= self.soc_max):
            raise ValueError(
                f"soc_initial ({self.soc_initial}) must be within "
                f"[soc_min={self.soc_min}, soc_max={self.soc_max}]"
            )
        return self

    @property
    def usable_kwh(self) -> float:
        return self.capacity_kwh * (self.soc_max - self.soc_min)


class Battery(StorageDevice):
    """Stationary battery energy storage system (BESS)."""

    device_type: DeviceType = DeviceType.BATTERY

    max_charge_kw: PositiveFloat = Field(description="Maximum charging power (kW).")
    max_discharge_kw: PositiveFloat = Field(
        description="Maximum discharging power (kW)."
    )
    charge_efficiency: EfficiencyFloat = Field(default=0.95)
    discharge_efficiency: EfficiencyFloat = Field(default=0.95)
    max_cycles_per_day: PositiveFloat = Field(
        default=1.0, description="Calendar degradation limit (cycles/day)."
    )
    ramp_kw_per_hour: PositiveFloat | None = Field(
        default=None,
        description="Maximum power ramp rate (kW/h). None = unconstrained.",
    )

    @model_validator(mode="after")
    def _validate_device_type(self) -> Battery:
        if self.device_type != DeviceType.BATTERY:
            raise ValueError(
                f"Battery device_type must be BATTERY, got {self.device_type}"
            )
        return self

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

    cop: PositiveFloat = Field(
        default=3.5,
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

    @model_validator(mode="after")
    def _validate_device_type(self) -> HeatPump:
        if self.device_type != DeviceType.HEAT_PUMP:
            raise ValueError(
                f"HeatPump device_type must be HEAT_PUMP, got {self.device_type}"
            )
        return self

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

    @model_validator(mode="after")
    def _validate_boiler(self) -> Boiler:
        if self.device_type != DeviceType.BOILER:
            raise ValueError(
                f"Boiler device_type must be BOILER, got {self.device_type}"
            )
        if not self.fuel.strip():
            raise ValueError("Boiler fuel must be a non-empty string")
        return self

    @property
    def peak_power_kw(self) -> float:
        return self.max_thermal_kw

    def metadata(self) -> dict[str, object]:
        return {
            "type": self.device_type,
            "max_thermal_kw": self.max_thermal_kw,
            "fuel": self.fuel,
        }
