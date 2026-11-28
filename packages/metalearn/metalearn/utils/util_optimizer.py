"""Shared optimization inputs, battery dynamics and DRL normalization.

Environment construction and experiment persistence belong in workflow.py.
This module does not require Gymnasium, Gurobi or MetaLearnEnv to be imported.
"""
from dataclasses import dataclass
from numbers import Integral
from typing import Mapping, Optional, Protocol

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class OptimizerSettings:
    """Configuration for independent-building or joint-aggregator scheduling."""

    scheduling_mode: str = "building"
    time_steps: Optional[int] = 96
    grid_import_nominal_power: Optional[float] = None
    grid_export_nominal_power: Optional[float] = None
    aggregator_grid_nominal_power: Optional[float] = None

    # Power limits [kW]; None, infinity or Gurobi's 1e100 mean unlimited.
    intraday_market_limit: Optional[float] = np.inf
    balancing_market_limit: Optional[float] = np.inf
    imbalance_market_limit: Optional[float] = np.inf

    terminal_soc_penalty: float = 0.10
    time_limit: float = 120.0
    mip_gap: Optional[float] = None
    verbose: bool = False

    @classmethod
    def from_config(cls, values: Mapping, **overrides):
        """Load current or saved settings; ignore the obsolete restore switch."""
        parameters = dict(values)
        parameters.pop("restore_initial_soc", None)
        parameters.update(overrides)
        return cls(**parameters)

    def __post_init__(self) -> None:
        if self.time_steps is not None and (
            isinstance(self.time_steps, bool)
            or not isinstance(self.time_steps, Integral)
            or self.time_steps <= 0
        ):
            raise ValueError("time_steps must be a positive integer or None.")
        object.__setattr__(self, "scheduling_mode", normalize_mode(self.scheduling_mode))

        for name in (
            "grid_import_nominal_power", "grid_export_nominal_power",
            "aggregator_grid_nominal_power", "intraday_market_limit",
            "balancing_market_limit", "imbalance_market_limit",
        ):
            value = getattr(self, name)
            if value is not None and (np.isnan(value) or value < 0.0):
                raise ValueError(f"{name} must be nonnegative, unlimited, or None.")

        if not np.isfinite(self.time_limit) or self.time_limit <= 0.0:
            raise ValueError("time_limit must be positive and finite.")
        if self.mip_gap is not None and (
            not np.isfinite(self.mip_gap) or self.mip_gap < 0.0
        ):
            raise ValueError("mip_gap must be finite and nonnegative or None.")

        if (
            not np.isfinite(self.terminal_soc_penalty)
            or self.terminal_soc_penalty < 0
        ):
            raise ValueError("terminal_soc_penalty must be finite and nonnegative.")


@dataclass(frozen=True)
class BuildingData:
    """Episode-relative optimization inputs for one building.

    load/pv/day_ahead_net_energy are kWh per timestep; prices are currency/kWh.
    pv is converted generation, not the raw solar_generation profile in data.py.
    Field names are retained for existing environment/agent consumers.
    """

    name: str
    load: np.ndarray
    pv: np.ndarray
    price: np.ndarray
    price_surplus: np.ndarray
    price_shortage: np.ndarray
    intra_day_price: np.ndarray
    balancing_up_price: np.ndarray
    balancing_down_price: np.ndarray
    regulation_state: np.ndarray
    day_ahead_net_energy: np.ndarray
    battery_capacity: float
    battery_power: float
    battery_min_soc: float
    battery_initial_energy: float
    battery_efficiency: float

    @property
    def horizon(self) -> int:
        return len(self.load)


class FlexDevice(Protocol):
    """Continuous, zero-feasible device adapter; bounds must certify all interiors.

    Future discrete/thermal adapters must enforce their dynamics and viability.
    Extend observations for thermal/commitment state; battery energy alone is
    not a sufficient state for heterogeneous devices.
    """
    energy: float
    def reset(self): ...
    def bounds(self, dt: float) -> tuple[float, float]: ...
    def apply(self, q: float, dt: float) -> dict: ...


@dataclass
class Battery:
    """Fixed-parameter battery: positive grid energy charges, negative discharges.

    capacity/initial_energy are kWh; nominal_power is kW; dt is hours.
    efficiency is per-direction efficiency, not full round-trip efficiency.
    """
    capacity: float
    nominal_power: float
    initial_energy: float
    min_soc: float = 0.0
    efficiency: float = 0.95

    def __post_init__(self):
        values = (self.capacity, self.nominal_power, self.initial_energy,
                  self.min_soc, self.efficiency)
        if not np.isfinite(values).all():
            raise ValueError("Battery parameters must be finite.")
        if self.capacity < 0 or self.nominal_power < 0:
            raise ValueError("Negative battery size.")
        if not 0 <= self.min_soc <= 1 or not 0 < self.efficiency <= 1:
            raise ValueError("Invalid SOC/efficiency.")
        if not self.capacity * self.min_soc <= self.initial_energy <= self.capacity:
            raise ValueError("Initial energy outside SOC bounds.")
        self.reset()

    def reset(self):
        self.energy = float(self.initial_energy)

    @property
    def soc(self):
        return self.energy / self.capacity if self.capacity else 0.0

    def bounds(self, dt):
        if not np.isfinite(dt) or dt <= 0:
            raise ValueError("dt must be positive and finite.")
        discharge_limit = min(
            self.nominal_power * dt,
            self.efficiency * (self.energy - self.capacity * self.min_soc),
        )
        charge_limit = min(
            self.nominal_power * dt,
            (self.capacity - self.energy) / self.efficiency,
        )
        return -max(0.0, discharge_limit), max(0.0, charge_limit)

    def apply(self, q, dt):
        lo, hi = self.bounds(dt)
        if not np.isfinite(q) or not lo - 1e-7 <= q <= hi + 1e-7:
            raise ValueError("Infeasible battery dispatch.")
        q = float(np.clip(q, lo, hi))
        charge, discharge = max(q, 0.0), max(-q, 0.0)
        before = self.energy
        self.energy += self.efficiency * charge - discharge / self.efficiency
        self.energy = float(np.clip(self.energy, self.capacity * self.min_soc,
                                    self.capacity))
        return dict(charge=charge, discharge=discharge, energy_balance=q,
                    energy_before=before, energy=self.energy,
                    soc=self.soc)


def battery_from_building(building):
    """Copy the building's current battery parameters and energy into an adapter.

    The core's round_trip_efficiency property already returns sqrt(efficiency).
    """
    storage = building.electrical_storage
    return Battery(
        capacity=float(storage.capacity), nominal_power=float(storage.nominal_power),
        initial_energy=float(storage.energy_init),
        min_soc=float(1 - storage.depth_of_discharge),
        efficiency=float(storage.round_trip_efficiency),
    )


def market_limit(value):
    """Normalize None, infinity and Gurobi's 1e100 sentinel without importing it."""
    value = np.inf if value is None else float(value)
    if np.isnan(value) or value < 0:
        raise ValueError("Market/grid limit must be nonnegative.")
    return np.inf if value >= 1e100 else value


def energy_limit(power, dt):
    """Convert kW to kWh/timestep, handling unlimited limits first."""
    if not np.isfinite(dt) or dt <= 0:
        raise ValueError("dt must be positive and finite.")
    return market_limit(power) * dt


def normalize_mode(mode):
    if not isinstance(mode, str):
        raise ValueError("scheduling_mode must be a string.")
    mode = mode.strip().lower().replace("-", "_")
    if mode in ("building", "buildings", "individual", "prosumer"):
        return "building"
    if mode in ("aggregator", "central", "district", "joint"):
        return "aggregator"
    raise ValueError("Unknown scheduling_mode.")


def slice_data(values, start, horizon):
    if (isinstance(start, bool) or not isinstance(start, Integral) or start < 0
            or isinstance(horizon, bool) or not isinstance(horizon, Integral)
            or horizon <= 0):
        raise ValueError("start must be a nonnegative integer; horizon must be positive.")
    values = np.asarray(values, dtype=float).reshape(-1)[start:start + horizon]
    if len(values) != horizon or not np.isfinite(values).all():
        raise ValueError("Missing or non-finite episode data.")
    return values.copy()


def get_data(building, start, horizon=1):
    """Read an episode-relative window; default is only the current timestep.

    Uses MetaLearn's existing episode-sliced series and PV conversion.
    battery_initial_energy reflects the source building's current energy. When
    AggregatorEnv owns dispatch, its separate battery state must be read there.
    """
    energy_simulation, prices = building.energy_simulation, building.pricing

    def read(source, name):
        return slice_data(getattr(source, name), start, horizon)

    battery = battery_from_building(building)
    fields = {
        "price": "electricity_pricing",
        "price_surplus": "price_surplus",
        "price_shortage": "price_shortage",
        "intra_day_price": "intraday_pricing",
        "balancing_up_price": "price_dispatch_up",
        "balancing_down_price": "price_dispatch_down",
        "regulation_state": "regulation_state",
    }
    pricing = {key: read(prices, name) for key, name in fields.items()}
    regulation_state = pricing["regulation_state"]
    if not np.isin(regulation_state, (-1, 0, 1, 2)).all():
        raise ValueError("Invalid regulation_state.")
    pricing["regulation_state"] = regulation_state.astype(int)
    pv = building.pv.get_generation(read(energy_simulation, "solar_generation"))
    return BuildingData(
        name=building.name,
        load=read(energy_simulation, "non_shiftable_load"),
        pv=slice_data(pv, 0, horizon),
        day_ahead_net_energy=read(energy_simulation, "day_ahead_net_electricity_consumption"),
        battery_capacity=battery.capacity,
        battery_power=battery.nominal_power,
        battery_min_soc=battery.min_soc,
        battery_initial_energy=battery.initial_energy,
        battery_efficiency=battery.efficiency,
        **pricing,
    )


@dataclass(frozen=True)
class ObservationNormalizer:
    """Training-fitted bounds in the full AggregatorEnv.OBSERVATIONS order.

    All 12 features are scaled independently; the environment selects its mode
    and observation variant afterwards. Reuse requires the same portfolio, timestep,
    episode length and feature order. Fit never belongs in test-time reset().
    """

    low: tuple
    high: tuple

    @classmethod
    def fit(cls, training_data, *, episode_steps, batteries, dt):
        """training_data: DataFrame of training-only portfolio energy/prices.

        Required columns:
            day_ahead_net_energy, net_energy,
            price_surplus, price_shortage,
            price_dispatch_up, price_dispatch_down

        Energy columns must represent the same building/portfolio aggregation
        used by the environment. net_energy means load minus PV, before control.
        """
        columns = [
            "day_ahead_net_energy",
            "net_energy",
            "price_surplus",
            "price_shortage",
            "price_dispatch_up",
            "price_dispatch_down",
        ]
        values = training_data.loc[:, columns].to_numpy(dtype=float)

        if len(values) == 0 or not np.isfinite(values).all():
            raise ValueError("Training normalization data must be finite.")
        if (isinstance(episode_steps, bool) or not isinstance(episode_steps, Integral)
                or episode_steps < 1 or not np.isfinite(dt) or dt <= 0):
            raise ValueError(
                "Episode length must be a positive integer; dt must be positive and finite."
            )

        # Robust training ranges; extreme observations will be clipped.
        data_low, data_high = np.quantile(values, [0.01, 0.99], axis=0)
        deviation_low, deviation_high = np.quantile(values[:, 0] - values[:, 1], [0.01, 0.99])

        batteries = list(batteries)
        if not batteries:
            raise ValueError("Provide at least one battery, including zero-capacity adapters.")
        flexibility = sum(b.nominal_power * dt for b in batteries)
        capacity = sum(b.capacity for b in batteries)

        low = np.array([
            0,
            data_low[0],
            data_low[1],
            0,
            deviation_low,
            0,
            0,
            *data_low[2:],
            -1,
        ], dtype=float)

        high = np.array([
            episode_steps - 1,
            data_high[0],
            data_high[1],
            capacity,
            deviation_high,
            flexibility,
            flexibility,
            *data_high[2:],
            2,
        ], dtype=float)

        return cls(tuple(low), tuple(high))

    def __post_init__(self):
        low, high = np.asarray(self.low, dtype=float), np.asarray(self.high, dtype=float)
        if (
            low.shape != (12,)
            or high.shape != (12,)
            or not np.isfinite(low).all()
            or not np.isfinite(high).all()
            or np.any(high < low)
        ):
            raise ValueError("Expected 12-feature normalization bounds; old runs require retraining.")
        # Frozen dataclasses do not otherwise protect caller-supplied lists/arrays.
        object.__setattr__(self, "low", tuple(low))
        object.__setattr__(self, "high", tuple(high))

    def transform(self, observation):
        raw = np.asarray(observation, dtype=float)
        low, high = np.asarray(self.low, dtype=float), np.asarray(self.high, dtype=float)

        if raw.shape != low.shape or not np.isfinite(raw).all():
            raise ValueError("Invalid raw observation.")

        width = high - low
        # Constant features use a unit scale and map their training value to 0.
        center = np.where(width > 0, (low + high) / 2, low)
        scale = np.where(width > 0, width / 2, 1.0)

        return np.clip((raw - center) / scale, -1.0, 1.0).astype(np.float32)


def fit_normalizer(meta_env, episode_steps, seed, *, building_name=None):
    """Fit on every episode of a TRAINING-ONLY source, regardless of sampling mode.

    Temporarily disable random selection and reset the episode index afterwards.
    Building data/state remains on the last visited episode: reset before use.
    The caller is responsible for supplying only the intended training window.
    Set building_name to fit one local actor's features rather than the portfolio.
    """
    frames = []
    random_episode_split = meta_env.random_episode_split
    meta_env.random_episode_split = False
    meta_env.episode_tracker.reset_episode_index()
    price_fields = {
        "price_surplus": "price_surplus",
        "price_shortage": "price_shortage",
        "price_dispatch_up": "balancing_up_price",
        "price_dispatch_down": "balancing_down_price",
    }
    try:
        if meta_env.get_max_episodes < 1:
            raise ValueError("Training source contains no episodes.")
        for episode in range(meta_env.get_max_episodes):
            meta_env.reset(seed=seed if episode == 0 else None)
            data = [get_data(building, 0, int(meta_env.time_steps))
                    for building in meta_env.buildings
                    if building_name is None or building.name == building_name]
            if not data:
                raise ValueError("Training source contains no buildings.")
            reference = data[0]
            for field in price_fields.values():
                if any(not np.allclose(getattr(item, field), getattr(reference, field))
                       for item in data[1:]):
                    raise ValueError(f"Portfolio buildings must share {field}.")
            frames.append(pd.DataFrame({
                "day_ahead_net_energy": np.sum(
                    [item.day_ahead_net_energy for item in data], axis=0
                ),
                "net_energy": np.sum([item.load - item.pv for item in data], axis=0),
                **{column: getattr(reference, field)
                   for column, field in price_fields.items()},
            }))

        return ObservationNormalizer.fit(
            training_data=pd.concat(frames, ignore_index=True),
            episode_steps=episode_steps,
            batteries=[battery_from_building(building) for building in meta_env.buildings
                       if building_name is None or building.name == building_name],
            dt=float(meta_env.dt),
        )
    finally:
        meta_env.random_episode_split = random_episode_split
        meta_env.episode_tracker.reset_episode_index()
