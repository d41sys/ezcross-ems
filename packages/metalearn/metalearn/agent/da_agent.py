"""Day-ahead baseline or price-optimal bidding for MetaLearnEnv.

Baseline uses load minus available PV, curtailing PV when constraints require it.
It ignores prices for scheduling but still reports priced consumption. Optimal
bidding minimizes signed day-ahead cost. Forecast inputs are used by default.
Both modes retain the existing hard terminal SOC rule and saving interfaces.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from numbers import Integral
from typing import Any, Dict, Mapping, Optional

import gurobipy as gp
import numpy as np
import pandas as pd
from gurobipy import GRB

from metalearn.metalearn import MetaLearnEnv
from metalearn.utils.util_optimizer import (
    battery_from_building, energy_limit, normalize_mode, slice_data,
)


@dataclass(frozen=True)
class OptimizerSettings:
    """Day-ahead settings; grid powers are kW and scheduled energies are kWh.

    Flexibility defaults to off for baseline and on for optimal bidding.
    no_export_buildings applies at each named building, including in a portfolio.
    """

    scheduling_mode: str = "building"
    time_steps: Optional[int] = None
    use_forecast: bool = True
    use_flexible_assets: Optional[bool] = None
    grid_nominal_power: float = 100.0
    aggregator_grid_nominal_power: Optional[float] = None
    restore_initial_soc: bool = True
    time_limit: float = 120.0
    mip_gap: Optional[float] = None
    verbose: bool = False
    bidding_mode: str = "optimal"
    no_export_buildings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.bidding_mode not in ("baseline", "optimal"):
            raise ValueError("bidding_mode must be 'baseline' or 'optimal'.")
        object.__setattr__(self, "scheduling_mode", normalize_mode(self.scheduling_mode))
        if self.use_flexible_assets is None:
            object.__setattr__(self, "use_flexible_assets", self.bidding_mode == "optimal")
        if isinstance(self.no_export_buildings, str):
            raise ValueError("no_export_buildings must be a sequence of building names.")
        object.__setattr__(self, "no_export_buildings", tuple(self.no_export_buildings))
        if self.time_steps is not None and (
            isinstance(self.time_steps, bool) or not isinstance(self.time_steps, Integral)
            or self.time_steps <= 0
        ):
            raise ValueError("time_steps must be a positive integer or None.")
        for name in ("grid_nominal_power", "aggregator_grid_nominal_power"):
            value = getattr(self, name)
            if value is None and name == "aggregator_grid_nominal_power":
                continue
            if np.isnan(value) or value <= 0:
                raise ValueError(f"{name} must be positive.")
        if not np.isfinite(self.time_limit) or self.time_limit <= 0:
            raise ValueError("time_limit must be positive and finite.")
        if self.mip_gap is not None and (not np.isfinite(self.mip_gap) or self.mip_gap < 0):
            raise ValueError("mip_gap must be finite and non-negative or None.")


@dataclass(frozen=True)
class BuildingData:
    """Optimization inputs read from one environment building."""

    name: str
    load: np.ndarray
    pv: np.ndarray
    price: np.ndarray
    battery_capacity: float
    battery_power: float
    battery_min_soc: float
    battery_initial_energy: float
    battery_efficiency: float

    @property
    def horizon(self) -> int:
        return len(self.load)


@dataclass
class OptimizationResult:
    """Solver status and extracted schedule."""

    status: int
    status_name: str
    objective: Optional[float] = None
    mip_gap: Optional[float] = None
    variables: Optional[Dict[str, Any]] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def solved(self) -> bool:
        return self.variables is not None


class DayAheadAgent:
    """Solve the current environment episode at building or aggregator level.

    The environment is the source of truth for data and device parameters. To
    add another device, extend ``BuildingData`` and ``_add_building``; the
    building/aggregator solve workflow does not need to change.
    """

    def __init__(
        self,
        env: MetaLearnEnv,
        settings: Optional[OptimizerSettings] = None,
    ) -> None:
        self.env = getattr(env, "unwrapped", env)
        self.settings = settings if settings is not None else OptimizerSettings()
        self.bidding_mode = self.settings.bidding_mode
        self.results: Dict[str, OptimizationResult] = {}
        self._episode_info = pd.DataFrame()

        names = [building.name for building in self.env.buildings]
        if not names:
            raise ValueError("MetaLearnEnv must contain at least one building.")
        if len(names) != len(set(names)):
            raise ValueError("Building names must be unique.")

    @property
    def episode_info(self) -> pd.DataFrame:
        return self._episode_info.copy()

    def reset(self) -> None:
        """Clear cached schedules without changing the source environment."""
        self.results = {}
        self._episode_info = pd.DataFrame()

    def predict(
        self,
        observations: Optional[Any] = None,
        deterministic: bool = True,
        mode: Optional[str] = None,
    ) -> Mapping[str, OptimizationResult]:
        """Equivalent to solve(); also retain legacy predict("aggregator") calls."""
        if isinstance(observations, str) and mode is None:
            mode = observations
        return self.solve(mode)

    def solve(self, mode: Optional[str] = None) -> Mapping[str, OptimizationResult]:
        """Solve the current episode and return results by optimization scope."""

        mode = normalize_mode(mode or self.settings.scheduling_mode)
        start = int(self.env.time_step)
        remaining = int(self.env.time_steps) - start
        horizon = min(self.settings.time_steps or remaining, remaining)

        if horizon <= 0:
            raise ValueError("No time steps remain in the current episode.")

        data = {
            building.name: self._get_data(building, start, horizon)
            for building in self.env.buildings
        }
        unknown = set(self.settings.no_export_buildings).difference(data)
        if unknown:
            raise ValueError(f"Unknown no-export buildings: {sorted(unknown)}")
        self.results = (
            {name: self._solve_building(item) for name, item in data.items()}
            if mode == "building"
            else {"aggregator": self._solve_aggregator(data)}
        )
        self._episode_info = self._to_frame(self.results, start)
        return self.results

    def _get_data(self, building: Any, start: int, horizon: int) -> BuildingData:
        """Collect horizon-aligned data without duplicating environment state."""

        energy_simulation = building.energy_simulation
        pricing = building.pricing

        if self.settings.use_forecast:
            load = energy_simulation.non_shiftable_load_predicted_24h
            pv_profile = energy_simulation.solar_generation_predicted_24h
            price = pricing.electricity_pricing_predicted_24h
        else:
            load = energy_simulation.non_shiftable_load
            pv_profile = energy_simulation.solar_generation
            price = pricing.electricity_pricing

        load = slice_data(load, start, horizon)
        pv = np.asarray(building.pv.get_generation(
            slice_data(pv_profile, start, horizon)
        ), dtype=float).reshape(-1)
        pv = slice_data(pv, 0, horizon)
        if np.any(pv < 0):
            raise ValueError(f"Negative available PV generation for {building.name}.")
        battery = battery_from_building(building)
        return BuildingData(
            name=building.name, load=load, pv=pv,
            price=slice_data(price, start, horizon),
            battery_capacity=battery.capacity, battery_power=battery.nominal_power,
            battery_min_soc=battery.min_soc, battery_initial_energy=battery.initial_energy,
            battery_efficiency=battery.efficiency,
        )

    def _solve_building(self, data: BuildingData) -> OptimizationResult:
        model = self._set_model(f"day_ahead_{data.name}")
        grid = self._add_grid(
            model, data.name, self.settings.grid_nominal_power, data.horizon
        )
        building = self._add_building(model, data)
        model.addConstr(
            grid["import"] - grid["export"] == building["net_electricity_consumption"],
            name=f"{data.name}_grid_balance",
        )
        self._set_objective(model, grid, data.price, {data.name: building})
        return self._optimize(
            model,
            {"price": data.price, "grid": grid, "buildings": {data.name: building}},
            {"mode": "building", "building": data.name},
        )

    def _solve_aggregator(
        self,
        data: Mapping[str, BuildingData],
    ) -> OptimizationResult:
        price = (self._aggregator_price(data) if self.bidding_mode == "optimal"
                 else next(iter(data.values())).price)
        model = self._set_model("day_ahead_aggregator")
        horizon = next(iter(data.values())).horizon
        power = self.settings.aggregator_grid_nominal_power
        power = power or self.settings.grid_nominal_power * len(data)
        grid = self._add_grid(model, "aggregator", power, horizon)
        buildings = {
            name: self._add_building(model, item) for name, item in data.items()
        }

        for t in range(horizon):
            model.addConstr(
                grid["import"][t] - grid["export"][t]
                == gp.quicksum(item["net_electricity_consumption"][t] for item in buildings.values()),
                name=f"aggregator_grid_balance[{t}]",
            )

        self._set_objective(model, grid, price, buildings)
        return self._optimize(
            model,
            {"price": price, "grid": grid, "buildings": buildings},
            {"mode": "aggregator", "buildings": list(data)},
        )

    def _set_model(self, name: str) -> gp.Model:
        model = gp.Model(name)
        model.Params.OutputFlag = int(self.settings.verbose)
        model.Params.TimeLimit = self.settings.time_limit
        if self.settings.mip_gap is not None:
            model.Params.MIPGap = self.settings.mip_gap
        return model

    def _add_grid(
        self,
        model: gp.Model,
        prefix: str,
        nominal_power: float,
        horizon: int,
    ) -> Dict[str, gp.MVar]:
        limit = min(energy_limit(nominal_power, self.env.dt), GRB.INFINITY)
        energy_import = model.addMVar(
            horizon, lb=0.0, ub=limit, name=f"{prefix}_import"
        )
        energy_export = model.addMVar(
            horizon, lb=0.0, ub=limit, name=f"{prefix}_export"
        )
        is_importing = model.addMVar(
            horizon, vtype=GRB.BINARY, name=f"{prefix}_is_importing"
        )
        for t in range(horizon):
            model.addGenConstrIndicator(is_importing[t], True, energy_export[t] == 0.0)
            model.addGenConstrIndicator(is_importing[t], False, energy_import[t] == 0.0)
        return {
            "import": energy_import,
            "export": energy_export,
            "is_importing": is_importing,
        }

    def _add_building(self, model: gp.Model, data: BuildingData) -> Dict[str, Any]:
        """Add load, PV, BESS, and the building electricity balance."""

        limit = (
            data.battery_power * float(self.env.dt)
            if self.settings.use_flexible_assets
            else 0.0
        )
        minimum = data.battery_min_soc * data.battery_capacity
        charge = model.addMVar(
            data.horizon, lb=0.0, ub=limit, name=f"{data.name}_charge"
        )
        discharge = model.addMVar(
            data.horizon, lb=0.0, ub=limit, name=f"{data.name}_discharge"
        )
        is_charging = model.addMVar(
            data.horizon,
            ub=1.0 if self.settings.use_flexible_assets else 0.0,
            vtype=GRB.BINARY,
            name=f"{data.name}_is_charging",
        )
        energy = model.addMVar(
            data.horizon + 1,
            lb=minimum,
            ub=data.battery_capacity,
            name=f"{data.name}_battery_energy",
        )

        solar_generation = model.addMVar(
            data.horizon, lb=0.0, ub=data.pv, name=f"{data.name}_solar_generation"
        )
        net_electricity_consumption = model.addMVar(
            data.horizon,
            lb=0.0 if data.name in self.settings.no_export_buildings else -GRB.INFINITY,
            name=f"{data.name}_net_electricity_consumption",
        )

        model.addConstr(charge <= limit * is_charging)
        model.addConstr(discharge <= limit * (1.0 - is_charging))
        model.addConstr(energy[0] == data.battery_initial_energy)
        model.addConstr(
            energy[1:]
            == energy[:-1]
            + data.battery_efficiency * charge
            - discharge / data.battery_efficiency
        )
        if self.settings.restore_initial_soc:
            model.addConstr(energy[-1] == data.battery_initial_energy)
        model.addConstr(
            net_electricity_consumption == data.load - solar_generation + charge - discharge
        )

        return {
            "non_shiftable_load": data.load,
            "solar_generation": solar_generation,
            "solar_generation_available": data.pv,
            "net_electricity_consumption": net_electricity_consumption,
            "price": data.price,
            "battery": {
                "capacity": data.battery_capacity,
                "charge": charge,
                "discharge": discharge,
                "is_charging": is_charging,
                "energy": energy,
            },
        }

    def _set_objective(self, model: gp.Model, grid: Mapping[str, Any],
                       price: np.ndarray, buildings: Mapping[str, Any]) -> None:
        """Baseline maximizes PV use, then avoids needless battery throughput."""
        if self.bidding_mode == "baseline":
            curtailment = gp.quicksum(
                item["solar_generation_available"][t] - item["solar_generation"][t]
                for item in buildings.values() for t in range(len(item["non_shiftable_load"]))
            )
            throughput = gp.quicksum(
                item["battery"]["charge"][t] + item["battery"]["discharge"][t]
                for item in buildings.values() for t in range(len(item["non_shiftable_load"]))
            )
            model.ModelSense = GRB.MINIMIZE
            model.setObjectiveN(curtailment, 0, priority=2, abstol=0.0, reltol=0.0)
            model.setObjectiveN(throughput, 1, priority=1, abstol=0.0, reltol=0.0)
        else:
            model.setObjective(gp.quicksum(
                float(price[t]) * (grid["import"][t] - grid["export"][t])
                for t in range(len(price))
            ), GRB.MINIMIZE)

    @staticmethod
    def _aggregator_price(data: Mapping[str, BuildingData]) -> np.ndarray:
        prices = [item.price for item in data.values()]
        if any(not np.allclose(prices[0], price) for price in prices[1:]):
            raise ValueError(
                "Aggregator scheduling requires a common price. Add an explicit "
                "aggregator tariff before using different building prices."
            )
        return prices[0].copy()

    def _optimize(
        self,
        model: gp.Model,
        variables: Mapping[str, Any],
        metadata: Mapping[str, Any],
    ) -> OptimizationResult:
        try:
            model.optimize()
            result = OptimizationResult(
                status=int(model.Status),
                status_name=self._status_name(model.Status),
                metadata={**metadata, "bidding_mode": self.bidding_mode},
            )
            if model.SolCount:
                result.objective = float(model.ObjVal)
                if model.IsMIP:
                    try:
                        result.mip_gap = float(model.MIPGap)
                    except (AttributeError, gp.GurobiError):
                        result.mip_gap = None
                result.variables = self._derive(self._extract(variables))
            return result
        finally:
            model.dispose()

    @classmethod
    def _extract(cls, value: Any) -> Any:
        if isinstance(value, Mapping):
            return {name: cls._extract(item) for name, item in value.items()}
        if isinstance(value, np.ndarray):
            return value.copy()
        if hasattr(value, "X"):
            return np.asarray(value.X).copy()
        if hasattr(value, "getValue"):
            return np.asarray(value.getValue()).copy()
        return value

    @staticmethod
    def _derive(variables: Dict[str, Any]) -> Dict[str, Any]:
        grid = variables["grid"]
        grid["net_energy"] = grid["import"] - grid["export"]
        for building in variables["buildings"].values():
            # Preserve existing result-dictionary keys for downstream callers.
            building["load"] = building["non_shiftable_load"]
            building["pv"] = building["solar_generation"]
            building["net_energy"] = building["net_electricity_consumption"]
            battery = building["battery"]
            battery["energy_balance"] = battery["charge"] - battery["discharge"]
            capacity = float(battery["capacity"])
            battery["soc"] = (
                battery["energy"] / capacity
                if capacity > 0.0
                else np.zeros_like(battery["energy"])
            )
        return variables

    def _to_frame(
        self,
        results: Mapping[str, OptimizationResult],
        start: int,
    ) -> pd.DataFrame:
        """Return one tidy row per building and scheduled time step."""

        frames = []
        tracker = self.env.episode_tracker
        episode_start = tracker.episode_start_time_step
        building_indices = {
            building.name: index for index, building in enumerate(self.env.buildings)
        }

        for result in results.values():
            if not result.solved:
                continue
            variables = result.variables
            grid = variables["grid"]
            mode = result.metadata["mode"]

            for name, building in variables["buildings"].items():
                battery = building["battery"]
                net_electricity_consumption = building["net_electricity_consumption"]
                price = building["price"]
                steps = np.arange(start, start + len(building["non_shiftable_load"]))
                frames.append(
                    pd.DataFrame(
                        {
                            "episode": self.env.episode,
                            "time_step": steps,
                            "absolute_time_step": episode_start + steps,
                            "mode": mode,
                            "optimization_status": result.status_name,
                            "objective": result.objective,
                            "mip_gap": result.mip_gap,
                            "grid_scope": name if mode == "building" else "aggregator",
                            "building_index": building_indices[name],
                            "building_name": name,
                            "electricity_price": price,
                            "non_shiftable_load": building["non_shiftable_load"],
                            "solar_generation": building["solar_generation"],
                            "battery_charge": battery["charge"],
                            "battery_discharge": battery["discharge"],
                            "battery_energy_balance": battery["energy_balance"],
                            "battery_soc": battery["soc"][:-1],
                            "battery_soe": battery["energy"][:-1],
                            "grid_import": grid["import"],
                            "grid_export": grid["export"],
                            "grid_net_energy": grid["net_energy"],
                            "day_ahead_net_electricity_consumption": net_electricity_consumption,
                            "day_ahead_net_electricity_consumption_cost": (
                                net_electricity_consumption * price
                            ),
                            "day_ahead_electrical_storage_electricity_consumption": battery["energy_balance"],
                            "day_ahead_electrical_storage_soc": battery["soc"][:-1],
                        }
                    )
                )
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    def save_building_results(
        self,
        episodes_info: Optional[pd.DataFrame] = None,
    ) -> Dict[str, Path]:
        """Write day-ahead building schedules into their original input CSVs.

        Pass the concatenated ``episodes_info`` to save several episodes at
        once. If a time step appears more than once, the latest schedule wins.
        """

        info = self.episode_info if episodes_info is None else episodes_info.copy()
        columns = [
            "day_ahead_net_electricity_consumption",
            "day_ahead_net_electricity_consumption_cost",
            "day_ahead_electrical_storage_electricity_consumption",
        ]
        # Accept legacy frames; new schedules also persist the SOC expected by EnergySimulation.
        if "day_ahead_electrical_storage_soc" not in info and "battery_soc" in info:
            info["day_ahead_electrical_storage_soc"] = info["battery_soc"]
        if "day_ahead_electrical_storage_soc" in info:
            columns.append("day_ahead_electrical_storage_soc")
        required = {"building_name", "absolute_time_step", *columns}
        missing = required.difference(info.columns)

        if info.empty:
            raise ValueError("episodes_info is empty; there are no results to save.")
        if missing:
            raise ValueError(f"episodes_info is missing columns: {sorted(missing)}")

        schema = self._load_schema()
        saved_files: Dict[str, Path] = {}

        for building_name, rows in info.groupby("building_name", sort=False):
            building_schema = schema["buildings"].get(building_name)
            if building_schema is None:
                raise KeyError(f"{building_name} is not defined in the environment schema.")

            filepath = Path(building_schema["energy_simulation"])
            if not filepath.is_absolute():
                filepath = Path(self.env.root_directory) / filepath

            source = pd.read_csv(filepath)
            rows = rows.drop_duplicates("absolute_time_step", keep="last")
            rows = rows.sort_values("absolute_time_step")
            indices = rows["absolute_time_step"].to_numpy(dtype=int)

            if indices.min() < 0 or indices.max() >= len(source):
                raise IndexError(
                    f"Day-ahead rows are outside the CSV range for {building_name}."
                )

            for column in columns:
                if column not in source:
                    source[column] = np.nan

            source.loc[indices, columns] = rows[columns].to_numpy()
            source.to_csv(filepath, index=False)
            saved_files[building_name] = filepath

        return saved_files

    def save_episodes_info(
        self,
        filepath: str | Path,
        episodes_info: Optional[pd.DataFrame] = None,
    ) -> Path:
        """Save complete building and aggregator results as CSV or Parquet."""

        info = self.episode_info if episodes_info is None else episodes_info
        if info.empty:
            raise ValueError("episodes_info is empty; there are no results to save.")

        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)

        if filepath.suffix.lower() == ".parquet":
            info.to_parquet(filepath, index=False)
        elif filepath.suffix.lower() == ".csv":
            info.to_csv(filepath, index=False)
        else:
            raise ValueError("filepath must end with '.parquet' or '.csv'.")

        return filepath

    def _load_schema(self) -> Mapping[str, Any]:
        if isinstance(self.env.schema, Mapping):
            return self.env.schema

        schema_path = Path(self.env.schema)
        if not schema_path.is_file():
            schema_path = Path(self.env.root_directory) / "schema.json"
        if not schema_path.is_file():
            raise FileNotFoundError("Could not locate the environment schema file.")

        with schema_path.open(encoding="utf-8") as file:
            return json.load(file)

    @staticmethod
    def _status_name(status: int) -> str:
        names = {
            GRB.OPTIMAL: "OPTIMAL",
            GRB.TIME_LIMIT: "TIME_LIMIT",
            GRB.INFEASIBLE: "INFEASIBLE",
            GRB.UNBOUNDED: "UNBOUNDED",
            GRB.INF_OR_UNBD: "INF_OR_UNBD",
            GRB.SUBOPTIMAL: "SUBOPTIMAL",
            GRB.INTERRUPTED: "INTERRUPTED",
        }
        return names.get(status, f"STATUS_{status}")