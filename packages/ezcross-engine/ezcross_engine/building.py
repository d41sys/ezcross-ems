"""
Building — owns a collection of devices and exposes net-load / flexibility.

Mirrors CityLearn's building.py: a Building receives an EnergyProfile plus
optional device instances (PV, Battery, HeatPump …) and computes derived
quantities like net load and available flexibility band.

The Building itself is immutable; algorithms read from it and write back
results via HourlyDispatch records, never mutating the building.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ezcross_engine.controllers.config import BuildingControllerConfig
from ezcross_engine.data import EnergyProfile
from ezcross_engine.devices import (
    Battery,
    Device,
    DeviceType,
    HeatPump,
    NonNegativeFloat,
    PositiveFloat,
    SolarPV,
)


class FlexibilityBand(BaseModel):
    """Up-/down-regulation capacity available from a building (kW per hour)."""

    model_config = ConfigDict(frozen=True)

    flex_up: tuple[NonNegativeFloat, ...] = Field(
        description="Upward flexibility per hour (kW): how much load can be shed or "
        "BESS can discharge above baseline."
    )
    flex_down: tuple[NonNegativeFloat, ...] = Field(
        description="Downward flexibility per hour (kW): how much load can be added or "
        "BESS can charge below baseline."
    )

    @model_validator(mode="after")
    def _validate_lengths(self) -> FlexibilityBand:
        if len(self.flex_up) != len(self.flex_down):
            raise ValueError(
                f"flex_up length ({len(self.flex_up)}) != "
                f"flex_down length ({len(self.flex_down)})"
            )
        return self

    @property
    def horizon_hours(self) -> int:
        return len(self.flex_up)


class Building(BaseModel):
    """A building with energy assets.

    Holds the demand profile, optional PV / BESS / thermal devices, and
    computes:

    * ``net_load`` — demand minus PV generation (before BESS dispatch).
    * ``flexibility_band`` — hour-by-hour up/down regulation headroom from BESS.

    Parameters
    ----------
    name:
        Human-readable identifier (e.g. ``"office_a"``).
    building_type:
        Descriptive tag (RESIDENTIAL | OFFICE | SCHOOL | …).
    floor_area_m2:
        Gross floor area used in demand scaling calculations.
    energy_profile:
        Hourly electrical demand profile (kWh/h).
    pv:
        Attached PV system, or ``None``.
    battery:
        Attached stationary BESS, or ``None``.
    heat_pump:
        Attached heat pump, or ``None``.
    extra_devices:
        Any additional Device instances (EV chargers, boilers, …).
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(default="building")
    building_type: str = Field(
        default="RESIDENTIAL",
        description="RESIDENTIAL | OFFICE | SCHOOL | RETAIL | HOTEL | "
        "WAREHOUSE | PRODUCTION | MIXED",
    )
    floor_area_m2: PositiveFloat = Field(default=100.0)

    # Time-series data
    energy_profile: EnergyProfile = Field(
        description="Hourly electrical demand profile (kWh/h)."
    )
    pv_generation: EnergyProfile | None = Field(
        default=None,
        description="Hourly PV generation profile (kWh/h). "
        "Populated by forecasting.pv.forecast_pv().",
    )

    # Devices — optional; use dedicated typed fields so callers get IDE support
    pv: SolarPV | None = Field(default=None)
    battery: Battery | None = Field(default=None)
    heat_pump: HeatPump | None = Field(default=None)
    extra_devices: tuple[Device, ...] = Field(default_factory=tuple)
    controller_config: BuildingControllerConfig | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_building(self) -> Building:
        if not self.name.strip():
            raise ValueError("Building name must be a non-empty string")
        if self.pv_generation is not None:
            if len(self.pv_generation.values) != len(self.energy_profile.values):
                raise ValueError(
                    f"pv_generation length ({len(self.pv_generation.values)}) != "
                    f"energy_profile length ({len(self.energy_profile.values)})"
                )
            if (
                self.pv_generation.cadence_minutes
                != self.energy_profile.cadence_minutes
            ):
                raise ValueError(
                    "pv_generation cadence_minutes "
                    f"({self.pv_generation.cadence_minutes}) != "
                    "energy_profile cadence_minutes "
                    f"({self.energy_profile.cadence_minutes})"
                )
        seen_names: set[str] = set()
        for device in self.all_devices:
            if not device.name:
                continue
            if device.name in seen_names:
                raise ValueError(
                    f"Duplicate device name {device.name!r} in building {self.name!r}"
                )
            seen_names.add(device.name)
        return self

    # ── Derived properties ────────────────────────────────────────────────────

    @property
    def horizon_hours(self) -> int:
        return self.energy_profile.horizon_hours

    @property
    def net_load(self) -> tuple[float, ...]:
        """Demand minus PV generation (kWh/h).

        If no PV generation profile is attached, returns raw demand.
        Negative values (surplus PV) are preserved — algorithms decide
        whether to curtail or export.
        """
        demand = self.energy_profile.values
        if self.pv_generation is None:
            return demand
        return tuple(
            d - pv for d, pv in zip(demand, self.pv_generation.values, strict=True)
        )

    @property
    def all_devices(self) -> tuple[Device, ...]:
        """All attached Device instances."""
        devices: list[Device] = []
        for candidate in (self.pv, self.battery, self.heat_pump):
            if candidate is not None:
                devices.append(candidate)
        devices.extend(self.extra_devices)
        return tuple(devices)

    def devices_of_type(self, device_type: DeviceType) -> tuple[Device, ...]:
        return tuple(d for d in self.all_devices if d.device_type == device_type)

    @property
    def has_storage(self) -> bool:
        return any(isinstance(d, Battery) for d in self.all_devices)

    @property
    def total_pv_kw(self) -> float:
        return math.fsum(
            d.nominal_kw for d in self.all_devices if isinstance(d, SolarPV)
        )

    @property
    def total_storage_kwh(self) -> float:
        return math.fsum(
            d.capacity_kwh for d in self.all_devices if isinstance(d, Battery)
        )

    def flexibility_band(self) -> FlexibilityBand:
        """Hour-by-hour flexibility headroom from the attached BESS.

        Returns zero-filled bands if no usable battery is present.
        """
        n = self.horizon_hours
        usable_batteries = [
            d for d in self.all_devices if isinstance(d, Battery) and d.usable_kwh > 0.0
        ]
        if not usable_batteries:
            zeros: tuple[float, ...] = tuple(0.0 for _ in range(n))
            return FlexibilityBand(flex_up=zeros, flex_down=zeros)

        up_kw = math.fsum(b.max_discharge_kw for b in usable_batteries)
        down_kw = math.fsum(b.max_charge_kw for b in usable_batteries)
        up = tuple(up_kw for _ in range(n))
        down = tuple(down_kw for _ in range(n))
        return FlexibilityBand(flex_up=up, flex_down=down)

    def summary(self) -> dict[str, object]:
        return {
            "name": self.name,
            "type": self.building_type,
            "floor_area_m2": self.floor_area_m2,
            "horizon_hours": self.horizon_hours,
            "total_demand_kwh": self.energy_profile.total,
            "peak_demand_kw": self.energy_profile.peak,
            "total_pv_kw": self.total_pv_kw,
            "total_storage_kwh": self.total_storage_kwh,
            "device_count": len(self.all_devices),
        }
