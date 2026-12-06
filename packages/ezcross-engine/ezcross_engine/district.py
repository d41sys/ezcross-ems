"""
District — top-level container for a Local Energy Community (LEC).

Mirrors CityLearn's CityLearnEnv: owns a list of Buildings plus shared
grid/transformer limits, weather, pricing, and carbon data.

The District exposes:
* ``step(actions)`` — gymnasium-compatible single-step interface for RL agents.
* ``reset()``       — reset internal step counter.
* ``net_load``      — aggregate net load across all buildings (kWh/h).

Algorithms interact with a District via ``run_optimization(district, …)`` in
engine.py or directly via ``OptimizationAlgorithm.solve(district, forecast)``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ezcross_engine.building import Building
from ezcross_engine.data import (
    CarbonIntensity,
    ForecastBundle,
    PricingSchedule,
    WeatherData,
)
from ezcross_engine.devices import Battery, PositiveFloat
from ezcross_engine.timeseries import PositiveInt

# Default tariffs used by the step() reward when no forecast prices are given.
_DEFAULT_IMPORT_PRICE = 0.25
_DEFAULT_EXPORT_PRICE = 0.08
_SOC_BOUND_TOL = 1e-9


# ── Pure physics helpers (no mutation) ───────────────────────────────────────


def _require_finite_float(value: object, *, name: str) -> float:
    if isinstance(value, bool) or type(value).__name__ in ("bool", "bool_"):
        raise ValueError(f"{name} must be a finite float, not bool")
    if not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite float, got {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return num


def _require_non_negative_int(value: object, *, name: str) -> int:
    if (
        isinstance(value, bool)
        or type(value).__name__ in ("bool", "bool_")
        or not isinstance(value, int)
    ):
        raise ValueError(f"{name} must be a non-negative int")
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


@dataclass(frozen=True, slots=True)
class _BuildingStep:
    """Per-building outcome of a single step (immutable)."""

    net_kw: float
    charge_kw: float
    discharge_kw: float
    soc_kwh: float
    throughput_kwh: float


def _profile_at(values: tuple[float, ...], hour: int) -> float:
    """Return ``values[hour]`` clamped to the available range (0.0 if empty)."""
    if isinstance(hour, bool) or not isinstance(hour, int):
        raise ValueError("hour must be an integer")
    if not values:
        return 0.0
    index = min(max(0, hour), len(values) - 1)
    return float(values[index])


def _prices_at(forecast: ForecastBundle | None, hour: int) -> tuple[float, float]:
    """Return ``(import_price, export_price)`` at ``hour`` with sane defaults."""
    import_price = _DEFAULT_IMPORT_PRICE
    export_price = _DEFAULT_EXPORT_PRICE
    if forecast is not None:
        if forecast.price is not None:
            import_price = _profile_at(forecast.price.values, hour)
        if forecast.pricing_export is not None:
            export_price = _profile_at(forecast.pricing_export.values, hour)
    return import_price, export_price


def _step_building(
    *,
    battery: Battery | None,
    soc_kwh: float,
    setpoint_kw: float,
    demand_kw: float,
    pv_kw: float,
    dt_hours: float,
) -> _BuildingStep:
    """Apply one BESS setpoint and return the building's net load + new SoC.

    ``setpoint_kw`` > 0 charges, < 0 discharges. The setpoint is clipped to the
    battery's power limits and to the SoC headroom available this step. Net
    load (kW) is ``demand - pv + charge - discharge`` (positive = grid import).
    """
    dt = _require_finite_float(dt_hours, name="dt_hours")
    if dt <= 0.0:
        raise ValueError(f"dt_hours must be positive, got {dt}")
    demand = _require_finite_float(demand_kw, name="demand_kw")
    pv = _require_finite_float(pv_kw, name="pv_kw")
    setpoint = _require_finite_float(setpoint_kw, name="setpoint_kw")
    soc = _require_finite_float(soc_kwh, name="soc_kwh")

    if battery is None:
        return _BuildingStep(
            net_kw=demand - pv,
            charge_kw=0.0,
            discharge_kw=0.0,
            soc_kwh=soc,
            throughput_kwh=0.0,
        )

    soc_floor = battery.capacity_kwh * battery.soc_min
    soc_ceiling = battery.capacity_kwh * battery.soc_max
    if soc < soc_floor - _SOC_BOUND_TOL or soc > soc_ceiling + _SOC_BOUND_TOL:
        raise ValueError(
            f"soc_kwh ({soc}) is outside allowed battery bounds "
            f"[{soc_floor}, {soc_ceiling}]"
        )
    soc = max(soc_floor, min(soc_ceiling, soc))

    charge_kw = 0.0
    discharge_kw = 0.0
    new_soc = soc

    if setpoint > 0.0:
        room_kwh = max(0.0, soc_ceiling - soc)
        # Energy stored = charge_kw * dt * efficiency, so cap by room/efficiency.
        max_by_room_kw = room_kwh / (dt * battery.charge_efficiency)
        charge_kw = min(setpoint, battery.max_charge_kw, max_by_room_kw)
        new_soc = soc + charge_kw * dt * battery.charge_efficiency
    elif setpoint < 0.0:
        available_kwh = max(0.0, soc - soc_floor)
        # Energy delivered = discharge_kw * dt / efficiency, so cap accordingly.
        max_by_avail_kw = available_kwh * battery.discharge_efficiency / dt
        discharge_kw = min(-setpoint, battery.max_discharge_kw, max_by_avail_kw)
        new_soc = soc - discharge_kw * dt / battery.discharge_efficiency

    new_soc = max(soc_floor, min(soc_ceiling, new_soc))
    net_kw = demand - pv + charge_kw - discharge_kw
    throughput_kwh = (charge_kw + discharge_kw) * dt
    return _BuildingStep(
        net_kw=net_kw,
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        soc_kwh=new_soc,
        throughput_kwh=throughput_kwh,
    )


# ── Step result (gymnasium-like) ─────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class StepResult:
    """Result of a single ``District.step()`` call.

    Attributes
    ----------
    net_import_kw:
        Power drawn from the grid at this time step (kW). Negative = export.
    reward:
        Scalar reward signal (default: negative import cost). Pluggable via
        a reward function callable on the District.
    info:
        Per-building breakdown and debug metadata.
    terminated:
        True when the episode (horizon) has ended.
    """

    net_import_kw: float
    reward: float
    info: dict[str, object] = field(default_factory=dict)
    terminated: bool = False


# ── District ─────────────────────────────────────────────────────────────────


class District(BaseModel):
    """A Local Energy Community (LEC) / district.

    Parameters
    ----------
    name:
        Human-readable label (e.g. LEC ID from the platform).
    buildings:
        Buildings participating in the district optimisation.
    grid_limit_kw:
        Maximum import/export power at the point of common coupling (kW).
    transformer_limit_kw:
        MV/LV transformer capacity (kW). ``None`` = unconstrained.
    horizon_hours:
        Optimisation horizon length in hours (e.g. 24 or 8760).
    timestep_minutes:
        Resolution of each time step (default 60 = hourly).
    weather:
        Shared weather data for the district location.
    pricing:
        Hourly import/export tariff schedule.
    carbon:
        Hourly grid carbon intensity.
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(default="district")
    buildings: tuple[Building, ...] = Field(min_length=1)

    grid_limit_kw: PositiveFloat = Field(
        default=1_000.0, description="Grid connection limit (kW)."
    )
    transformer_limit_kw: PositiveFloat | None = Field(
        default=None,
        description="Transformer capacity (kW). None = unconstrained.",
    )
    horizon_hours: PositiveInt = Field(default=24)
    timestep_minutes: PositiveInt = Field(default=60)

    # Shared district-level data (optional; algorithms may use or ignore)
    weather: WeatherData | None = Field(default=None)
    pricing: PricingSchedule | None = Field(default=None)
    carbon: CarbonIntensity | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_district(self) -> District:
        if not self.name.strip():
            raise ValueError("District name must be a non-empty string")
        seen_names: set[str] = set()
        expected_len = self.buildings[0].horizon_hours
        for building in self.buildings:
            if building.name in seen_names:
                raise ValueError(
                    f"Duplicate building name {building.name!r} "
                    f"in district {self.name!r}"
                )
            seen_names.add(building.name)
            if building.horizon_hours != expected_len:
                raise ValueError(
                    f"Building {building.name!r} profile length "
                    f"({building.horizon_hours}) != expected length ({expected_len})"
                )
        return self

    # ── Derived properties ────────────────────────────────────────────────────

    @property
    def n_buildings(self) -> int:
        return len(self.buildings)

    @property
    def total_pv_kw(self) -> float:
        return math.fsum(b.total_pv_kw for b in self.buildings)

    @property
    def total_storage_kwh(self) -> float:
        return math.fsum(b.total_storage_kwh for b in self.buildings)

    @property
    def net_load(self) -> tuple[float, ...]:
        """Aggregate net electrical load across all buildings (kWh/h).

        Computed as the hour-wise sum of each building's ``net_load``.
        """
        loads = [b.net_load for b in self.buildings]
        return tuple(math.fsum(row) for row in zip(*loads, strict=True))

    @property
    def peak_net_load_kw(self) -> float:
        return max(self.net_load, default=0.0)

    # ── Gymnasium-compatible interface ────────────────────────────────────────

    def reset(self) -> dict[str, float]:
        """Return the initial per-building SoC state (kWh) for a new episode.

        The District is immutable, so episode state is returned rather than
        stored. Callers (e.g. :class:`EzcrossMultiAgentEnv`) own the mutable
        SoC dict and thread it back through :meth:`step`.

        Returns
        -------
        dict[str, float]
            Mapping ``building_name → initial SoC (kWh)`` for every building
            that has a battery. Buildings without a battery are omitted.
        """
        return {
            b.name: b.battery.capacity_kwh * b.battery.soc_initial
            for b in self.buildings
            if b.battery is not None
        }

    def step(
        self,
        actions: dict[str, float],
        *,
        hour: int,
        soc_state: dict[str, float],
        forecast: ForecastBundle | None = None,
    ) -> StepResult:
        """Advance one time step (pure) and return the step result.

        This is a pure function: it does not mutate the District or the input
        ``soc_state``. The updated SoC for the next step is returned in
        ``StepResult.info["soc_state"]``.

        Parameters
        ----------
        actions:
            Mapping of ``building_name → BESS setpoint (kW)``.
            Positive = charge, negative = discharge. Buildings absent from the
            mapping are treated as idle (setpoint 0).
        hour:
            Current hour index (0-based) into each building's profile.
        soc_state:
            Current per-building SoC (kWh), as produced by :meth:`reset` or a
            previous :meth:`step`.
        forecast:
            Optional forecast bundle; ``price``/``pricing_export`` at ``hour``
            are used for the default reward when present.

        Returns
        -------
        StepResult
            Net grid import (kW), default reward, per-building breakdown, the
            updated ``soc_state``, and the ``terminated`` flag.
        """
        step_hour = _require_non_negative_int(hour, name="hour")
        for action_key, action_val in actions.items():
            _require_finite_float(action_val, name=f"actions[{action_key!r}]")
        for soc_key, soc_val in soc_state.items():
            _require_finite_float(soc_val, name=f"soc_state[{soc_key!r}]")

        dt_hours = self.timestep_minutes / 60.0
        new_soc: dict[str, float] = dict(soc_state)
        per_building: dict[str, dict[str, float]] = {}

        building_net_kw: list[float] = []
        throughputs_kwh: list[float] = []

        for building in self.buildings:
            demand_kw = _profile_at(building.energy_profile.values, step_hour)
            pv_kw = (
                _profile_at(building.pv_generation.values, step_hour)
                if building.pv_generation is not None
                else 0.0
            )
            setpoint_kw = _require_finite_float(
                actions.get(building.name, 0.0),
                name=f"actions[{building.name!r}]",
            )
            if building.name in soc_state:
                current_soc = _require_finite_float(
                    soc_state[building.name],
                    name=f"soc_state[{building.name!r}]",
                )
            elif building.battery is not None:
                current_soc = (
                    building.battery.capacity_kwh * building.battery.soc_initial
                )
            else:
                current_soc = 0.0

            outcome = _step_building(
                battery=building.battery,
                soc_kwh=current_soc,
                setpoint_kw=setpoint_kw,
                demand_kw=demand_kw,
                pv_kw=pv_kw,
                dt_hours=dt_hours,
            )
            if building.battery is not None:
                new_soc[building.name] = outcome.soc_kwh
            building_net_kw.append(outcome.net_kw)
            throughputs_kwh.append(outcome.throughput_kwh)
            per_building[building.name] = {
                "net_kw": outcome.net_kw,
                "charge_kw": outcome.charge_kw,
                "discharge_kw": outcome.discharge_kw,
                "soc_kwh": outcome.soc_kwh,
            }

        district_net_kw = math.fsum(building_net_kw)
        total_throughput_kwh = math.fsum(throughputs_kwh)
        import_kw = min(max(0.0, district_net_kw), self.grid_limit_kw)
        export_kw = min(max(0.0, -district_net_kw), self.grid_limit_kw)
        unmet_kw = max(0.0, district_net_kw - import_kw)
        curtailed_kw = max(0.0, -district_net_kw - export_kw)

        transformer_excess_kw = 0.0
        if self.transformer_limit_kw is not None:
            transformer_excess_kw = max(
                0.0,
                max(import_kw, export_kw) - self.transformer_limit_kw,
            )

        price, export_price = _prices_at(forecast, step_hour)
        reward = export_kw * export_price * dt_hours - import_kw * price * dt_hours

        terminated = step_hour >= self.horizon_hours - 1
        return StepResult(
            net_import_kw=import_kw - export_kw,
            reward=reward,
            info={
                "soc_state": new_soc,
                "import_kw": import_kw,
                "export_kw": export_kw,
                "unmet_kw": unmet_kw,
                "curtailed_kw": curtailed_kw,
                "transformer_excess_kw": transformer_excess_kw,
                "throughput_kwh": total_throughput_kwh,
                "buildings": per_building,
            },
            terminated=terminated,
        )

    # ── Metadata ─────────────────────────────────────────────────────────────

    def summary(self) -> dict[str, object]:
        return {
            "name": self.name,
            "n_buildings": self.n_buildings,
            "horizon_hours": self.horizon_hours,
            "timestep_minutes": self.timestep_minutes,
            "grid_limit_kw": self.grid_limit_kw,
            "transformer_limit_kw": self.transformer_limit_kw,
            "total_pv_kw": self.total_pv_kw,
            "total_storage_kwh": self.total_storage_kwh,
            "peak_net_load_kw": self.peak_net_load_kw,
            "buildings": [b.summary() for b in self.buildings],
        }
