import os
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

import gurobipy as gp
from gurobipy import GRB
import numpy as np
import pandas as pd

from metalearn.base import Environment
from metalearn.metalearn import MetaLearnEnv
from metalearn.data import DataSet

LOGGER = logging.getLogger(__name__)


@dataclass
class OptimizerSettings:
    """Configuration for :class:`DayAheadAgent`."""

    scheduling_mode: str = "aggregator"
    time_steps: Optional[int] = 24
    replan_frequency: int = 24
    use_forecast: bool = True
    time_limit: float = 600.0
    verbose: bool = False

    grid_nominal_power: float = 100.0
    aggregator_grid_nominal_power: Optional[float] = 100000
    end_of_horizon_soc_constraint: bool = False
    action_scaling: str = "nominal_power"

    # Prosumer prices used in the lower-level objective and aggregator profit.
    # prosumer_price: float = 0.25
    # prosumer_sell_discount: float = 0.13

    prosumer_retail_import_price: float = 0.14
    prosumer_retail_export_price: float = 0.03

    # Battery throughput degradation cost in currency/kWh.
    degradation_cost: float = 0.01

    # Big-M bound for dual variables in KKT complementarity constraints.
    dual_bound: float = 1000.0

    # Gurobi controls.
    mip_gap: float = 1e-4
    threads: int = 0


@dataclass
class OptimizationResult:
    """Container for solved optimization results."""

    status: int
    status_name: str
    objective: Optional[float] = None
    mip_gap: Optional[float] = None
    variables: Optional[Mapping[str, Any]] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def solved(self) -> bool:
        return self.variables is not None


class DayAheadAgent(Environment):
    """Day-ahead optimizer with Gurobi direct and Big-M KKT aggregator modes."""

    def __init__(self, env: MetaLearnEnv, settings: Optional[OptimizerSettings] = None, **kwargs: Any):
        self.env = env
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        self.buildings = wrapped.buildings
        self.building_metadata = self._get_building_metadata()
        self.episode_time_steps = wrapped.time_steps
        self.action_names = self._get_action_names()
        self.observation_names = self._get_observation_names()
        self.settings = settings or OptimizerSettings()
        self.reset()

    # ------------------------------------------------------------------
    # Properties and CityLearn-style metadata
    # ------------------------------------------------------------------

    @property
    def env(self) -> MetaLearnEnv:
        return self.__env

    @env.setter
    def env(self, env: MetaLearnEnv):
        self.__env = env

    @property
    def time_steps(self) -> int:
        horizon = self.settings.time_steps or self.episode_time_steps
        return min(horizon, self.episode_time_steps)

    @property
    def dt(self) -> float:
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        return wrapped.dt

    @property
    def episode(self) -> int:
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        return wrapped.episode

    @property
    def episode_tracker(self):
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        return wrapped.episode_tracker

    @property
    def results(self) -> Mapping[str, Any]:
        return self.__results

    @property
    def optimization_results(self) -> Mapping[str, OptimizationResult]:
        return self.__optimization_results

    @property
    def optimization_status_history(self) -> List[Mapping[str, Any]]:
        return self.__optimization_status_history

    @property
    def episode_info(self) -> Optional[pd.DataFrame]:
        return self.__episode_info

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def reset(self):
        super().reset()
        self.__results: Dict[str, Any] = {}
        self.__optimization_results: Dict[str, OptimizationResult] = {}
        self.__optimization_status_history: List[Mapping[str, Any]] = []
        self.__last_solve_time_step: Optional[int] = None
        self.__episode_info: Optional[pd.DataFrame] = None

    def predict(
        self,
        mode: Optional[str] = None,
        observations: Optional[List[List[float]]] = None,
        deterministic: Optional[bool] = None,
    ) -> Mapping[str, OptimizationResult]:
        mode = self._get_mode(self.settings.scheduling_mode if mode is None else mode)

        if mode == "building":
            results = self.get_building_scheduling(observations=observations)
        elif mode in {"district", "aggregator"}:
            results = self.get_aggregator_scheduling(observations=observations)
        else:
            raise ValueError("mode must be one of {'building', 'district', 'aggregator'}.")

        self.__optimization_results = dict(results)
        self.__last_solve_time_step = self.time_step
        self.__optimization_status_history.append({
            "episode": getattr(self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env, "episode", None),
            "time_step": self.time_step,
            "mode": mode,
            "status": {k: v.status_name for k, v in results.items()},
        })
        self.__episode_info = self.get_episode_info()
        return self.optimization_results

    def update(self, *args: Any, **kwargs: Any):
        return None

    # ------------------------------------------------------------------
    # Scheduling methods
    # ------------------------------------------------------------------

    def get_building_scheduling(self, observations: Optional[List[List[float]]] = None) -> Mapping[str, OptimizationResult]:
        results: Dict[str, OptimizationResult] = {}
        for building in self.buildings:
            data = self.get_data(building)
            model, variables = self.set_single_building_model(building, data, prefix=building.name)
            self.set_single_building_objective(model, variables, data)
            result = self.optimize(model, variables, metadata={"building": building.name, "mode": "building"})
            results[building.name] = result
        return results

    def get_aggregator_scheduling(self, observations: Optional[List[List[float]]] = None) -> Mapping[str, OptimizationResult]:
        data = {b.name: self.get_data(b) for b in self.buildings}
        model, variables = self.set_aggregator_model(data)
        self.set_aggregator_objective(model, variables, data)
        result = self.optimize(model, variables, metadata={"mode": "aggregator", "formulation": "big_m_kkt"})
        return {"aggregator": result}

    # ------------------------------------------------------------------
    # Gurobi model setup
    # ------------------------------------------------------------------

    def _new_model(self, name: str) -> gp.Model:
        model = gp.Model(name)
        if not self.settings.verbose:
            model.Params.OutputFlag = 0
            model.Params.LogToConsole = 0
        model.Params.TimeLimit = self.settings.time_limit
        model.Params.MIPGap = self.settings.mip_gap
        model.Params.Threads = self.settings.threads
        return model

    # ------------------------------------------------------------------
    # Model construction
    # ------------------------------------------------------------------

    def set_single_building_model(self, building: Any, data: Mapping[str, np.ndarray], prefix: str):
        # Initilize optimization model
        model = self._new_model(f"dayahead_gurobi_{self._safe_prefix(prefix)}")
        p = self._safe_prefix(prefix)
        T = self.time_steps

        # Data
        storage = getattr(building, "electrical_storage", None)
        has_storage = storage is not None and getattr(storage, "capacity", 0.0) > 0
        min_soc = (1.0 - storage.depth_of_discharge) if has_storage else 0.0
        min_soe = (min_soc * storage.capacity) if has_storage else 0.0
        max_soe = storage.capacity if has_storage else 0.0
        initial_energy = storage.energy_init if has_storage else 0.0
        initial_soc = (initial_energy / storage.capacity) if has_storage else 0.0
        eta = storage.round_trip_efficiency if has_storage else 1.0
        max_charge = (storage.nominal_power * building.dt) if has_storage else 0.0
        max_discharge = (storage.nominal_power * building.dt) if has_storage else 0.0
        max_grid_energy = self.settings.grid_nominal_power * building.dt

        # Grid
        grid = {
            "energy_import": model.addMVar(T, lb=0.0, ub=max_grid_energy, name=f"{p}_grid_energy_import"),
            "energy_export": model.addMVar(T, lb=0.0, ub=max_grid_energy, name=f"{p}_grid_energy_export"),
            "mode": model.addMVar(T, vtype=GRB.BINARY, name=f"{p}_grid_mode"),
        }

        storage_vars = {
            "energy_charge": model.addMVar(T, lb=0.0, ub=max_charge, name=f"{p}_storage_charge"),
            "energy_discharge": model.addMVar(T, lb=0.0, ub=max_discharge, name=f"{p}_storage_discharge"),
            "mode": model.addMVar(T, vtype=GRB.BINARY, name=f"{p}_storage_mode"),
            "soe": model.addMVar(T + 1, lb=min_soe, ub=max_soe, name=f"{p}_storage_energy"),
            "soc": model.addMVar(T + 1, lb=min_soc, ub=1.0, name=f"{p}_storage_soc"),
        }

        model.addConstr(storage_vars["soe"][0] == initial_energy, name=f"{p}_initial_energy")
        model.addConstr(storage_vars["soc"][0] == initial_soc, name=f"{p}_initial_soc")

        if self.settings.end_of_horizon_soc_constraint:
            model.addConstr(storage_vars["energy"][T] >= initial_energy, name=f"{p}_terminal_energy")
            model.addConstr(storage_vars["soc"][T] >= initial_soc, name=f"{p}_terminal_soc")

        for t in range(T):
            model.addConstr(grid["energy_import"][t] <= max_grid_energy * grid["mode"][t], name=f"{p}_grid_import_limit[{t}]")
            model.addConstr(grid["energy_export"][t] <= max_grid_energy * (1 - grid["mode"][t]), name=f"{p}_grid_export_limit[{t}]")
            model.addConstr(storage_vars["energy_charge"][t] <= max_charge * storage_vars["mode"][t], name=f"{p}_charge_limit[{t}]")
            model.addConstr(storage_vars["energy_discharge"][t] <= max_discharge * (1 - storage_vars["mode"][t]), name=f"{p}_discharge_limit[{t}]")
            model.addConstr(
                storage_vars["soe"][t + 1]
                == storage_vars["soe"][t] + eta * storage_vars["energy_charge"][t] - storage_vars["energy_discharge"][t] / eta,
                name=f"{p}_storage_dyn[{t}]",
            )
            if has_storage:
                model.addConstr(storage_vars["soc"][t] == storage_vars["soe"][t] / storage.capacity, name=f"{p}_soc_dyn[{t}]")
            else:
                model.addConstr(storage_vars["soc"][t] == 0.0, name=f"{p}_soc_dyn[{t}]")
            model.addConstr(
                grid["energy_import"][t]
                - grid["energy_export"][t]
                + data["solar_generation"][t]
                - data["non_shiftable_load"][t]
                + storage_vars["energy_discharge"][t]
                - storage_vars["energy_charge"][t]
                == 0.0,
                name=f"{p}_energy_balance[{t}]",
            )
        if has_storage:
            model.addConstr(storage_vars["soc"][T] == storage_vars["soe"][T] / storage.capacity, name=f"{p}_soc_dyn[{T}]")
        else:
            model.addConstr(storage_vars["soc"][T] == 0.0, name=f"{p}_soc_dyn[{T}]")

        variables = {
            "grid": grid,
            "electrical_storage": storage_vars,
            "non_shiftable_load": data["non_shiftable_load"],
            "solar_generation": data["solar_generation"],
            "electricity_pricing": data["electricity_pricing"],
            "day_ahead_electricity_pricing": data["day_ahead_electricity_pricing"],
            "prosumer_buy_electricity_pricing": data["prosumer_buy_electricity_pricing"],
            "prosumer_sell_electricity_pricing": data["prosumer_sell_electricity_pricing"],
        }
        return model, variables

    def set_single_building_objective(self, model: gp.Model, variables: Mapping[str, Any], data: Mapping[str, np.ndarray]):
        grid = variables["grid"]
        objective = gp.quicksum(
            data["prosumer_buy_electricity_pricing"][t] * grid["energy_import"][t]
            - data["prosumer_sell_electricity_pricing"][t] * grid["energy_export"][t]
            for t in range(self.time_steps)
        )
        # objective = gp.quicksum(
        #     data["day_ahead_electricity_pricing"][t] * grid["energy_import"][t]
        #     - data["day_ahead_electricity_pricing"][t] * grid["energy_export"][t]
        #     for t in range(self.time_steps)
        # )
        model.setObjective(objective, GRB.MINIMIZE)

    # ------------------------------------------------------------------
    # Aggregator Big-M KKT model
    # ------------------------------------------------------------------
    def set_aggregator_model(self, data: Mapping[str, Mapping[str, np.ndarray]]):
        model = self._new_model("dayahead_gurobi_bilevel_aggregator")
        T = self.time_steps

        max_aggregator_energy = self._aggregator_grid_max_energy()
        aggregator_grid = {
            "energy_import": model.addMVar(T, lb=0.0, ub=max_aggregator_energy, name="district_energy_import"),
            "energy_export": model.addMVar(T, lb=0.0, ub=max_aggregator_energy, name="district_energy_export"),
        }

        variables: Dict[str, Any] = {"aggregator_grid": aggregator_grid, "buildings": {}}

        for building in self.buildings:
            prefix = building.name
            variables["buildings"][prefix] = self.add_building_kkt_block(model, building, data[prefix], prefix)

        for t in range(T):
            model.addConstr(
                aggregator_grid["energy_import"][t]
                == gp.quicksum(variables["buildings"][b.name]["grid"]["energy_import"][t] for b in self.buildings),
                name=f"aggregator_import_coupling[{t}]",
            )
            model.addConstr(
                aggregator_grid["energy_export"][t]
                == gp.quicksum(variables["buildings"][b.name]["grid"]["energy_export"][t] for b in self.buildings),
                name=f"aggregator_export_coupling[{t}]",
            )

        return model, variables

    def add_building_kkt_block(self, model: gp.Model, building: Any, data: Mapping[str, np.ndarray], prefix: str) -> Mapping[str, Any]:
        p = self._safe_prefix(prefix)
        T = self.time_steps
        S = T + 1

        storage = getattr(building, "electrical_storage", None)
        has_storage = storage is not None and getattr(storage, "capacity", 0.0) > 0
        min_soc = (1.0 - storage.depth_of_discharge) if has_storage else 0.0
        min_soe = (min_soc * storage.capacity) if has_storage else 0.0
        max_soe = storage.capacity if has_storage else 0.0
        initial_energy = storage.energy_init if has_storage else 0.0
        initial_soc = (initial_energy / storage.capacity) if has_storage else 0.0
        eta = storage.round_trip_efficiency if has_storage else 1.0
        max_charge = (storage.nominal_power * building.dt) if has_storage else 0.0
        max_discharge = (storage.nominal_power * building.dt) if has_storage else 0.0
        max_grid_energy = self.settings.grid_nominal_power * building.dt
        c_deg = 1e-4
        # c_deg = self.settings.degradation_cost
        dual_bound = self.settings.dual_bound

        # Lower-level primal variables.
        energy_import = model.addMVar(T, lb=0.0, ub=max_grid_energy, name=f"{p}_grid_energy_import")
        energy_export = model.addMVar(T, lb=0.0, ub=max_grid_energy, name=f"{p}_grid_energy_export")
        energy_charge = model.addMVar(T, lb=0.0, ub=max_charge, name=f"{p}_storage_charge")
        energy_discharge = model.addMVar(T, lb=0.0, ub=max_discharge, name=f"{p}_storage_discharge")
        energy = model.addMVar(S, lb=min_soe, ub=max_soe, name=f"{p}_storage_energy")
        soc = model.addMVar(S, lb=min_soc, ub=1.0, name=f"{p}_storage_soc")

        # Equality-constraint dual variables.
        lam = model.addMVar(T, lb=-GRB.INFINITY, ub=GRB.INFINITY, name=f"{p}_kkt_lambda_energy_balance")
        gamma = model.addMVar(T, lb=-GRB.INFINITY, ub=GRB.INFINITY, name=f"{p}_kkt_gamma_storage_dyn")

        # Bound dual variables, all nonnegative and finite for Big-M.
        mu_import = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_mu_import_low")
        nu_import = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_nu_import_up")
        mu_export = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_mu_export_low")
        nu_export = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_nu_export_up")
        mu_charge = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_mu_charge_low")
        nu_charge = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_nu_charge_up")
        mu_discharge = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_mu_discharge_low")
        nu_discharge = model.addMVar(T, lb=0.0, ub=dual_bound, name=f"{p}_kkt_nu_discharge_up")
        mu_soe = model.addMVar(S, lb=0.0, ub=dual_bound, name=f"{p}_kkt_mu_soe_low")
        nu_soe = model.addMVar(S, lb=0.0, ub=dual_bound, name=f"{p}_kkt_nu_soe_up")

        # Primal feasibility.
        model.addConstr(energy[0] == initial_energy, name=f"{p}_initial_energy")
        model.addConstr(soc[0] == initial_soc, name=f"{p}_initial_soc")
        if self.settings.end_of_horizon_soc_constraint:
            model.addConstr(energy[T] == initial_energy, name=f"{p}_terminal_energy_fixed")
            model.addConstr(soc[T] == initial_soc, name=f"{p}_terminal_soc_fixed")

        for t in range(T):
            model.addConstr(
                energy_import[t]
                - energy_export[t]
                + data["solar_generation"][t]
                - data["non_shiftable_load"][t]
                + energy_discharge[t]
                - energy_charge[t]
                == 0.0,
                name=f"{p}_energy_balance[{t}]",
            )
            model.addConstr(
                energy[t + 1] == energy[t] + eta * energy_charge[t] - energy_discharge[t] / eta,
                name=f"{p}_storage_dyn[{t}]",
            )
            if has_storage:
                model.addConstr(soc[t] == energy[t] / storage.capacity, name=f"{p}_soc_dyn[{t}]")
            else:
                model.addConstr(soc[t] == 0.0, name=f"{p}_soc_dyn[{t}]")
        if has_storage:
            model.addConstr(soc[T] == energy[T] / storage.capacity, name=f"{p}_soc_dyn[{T}]")
        else:
            model.addConstr(soc[T] == 0.0, name=f"{p}_soc_dyn[{T}]")

        # KKT stationarity of the lower-level Lagrangian.
        buy_price = data["prosumer_buy_electricity_pricing"]
        sell_price = data["prosumer_sell_electricity_pricing"]

        for t in range(T):
            model.addConstr(buy_price[t] + lam[t] - mu_import[t] + nu_import[t] == 0.0, name=f"{p}_stat_import[{t}]")
            model.addConstr(-sell_price[t] - lam[t] - mu_export[t] + nu_export[t] == 0.0, name=f"{p}_stat_export[{t}]")
            model.addConstr(- lam[t] - eta * gamma[t] - mu_charge[t] + nu_charge[t] == 0.0, name=f"{p}_stat_charge[{t}]")
            model.addConstr(+ lam[t] + gamma[t] / eta - mu_discharge[t] + nu_discharge[t] == 0.0, name=f"{p}_stat_discharge[{t}]")

            # model.addConstr(c_deg - lam[t] - eta * gamma[t] - mu_charge[t] + nu_charge[t] == 0.0, name=f"{p}_stat_charge[{t}]")
            # model.addConstr(c_deg + lam[t] + gamma[t] / eta - mu_discharge[t] + nu_discharge[t] == 0.0, name=f"{p}_stat_discharge[{t}]")

        for s in range(1, S):
            if self.settings.end_of_horizon_soc_constraint and s == T:
                continue
            if s == T:
                model.addConstr(gamma[s - 1] - mu_soe[s] + nu_soe[s] == 0.0, name=f"{p}_stat_soe[{s}]")
            else:
                model.addConstr(gamma[s - 1] - gamma[s] - mu_soe[s] + nu_soe[s] == 0.0, name=f"{p}_stat_soe[{s}]")

        # Big-M complementarity constraints.
        self._add_complementarity(model, energy_import, mu_import, max_grid_energy, dual_bound, f"{p}_comp_import_low")
        self._add_complementarity(model, max_grid_energy - energy_import, nu_import, max_grid_energy, dual_bound, f"{p}_comp_import_up")
        self._add_complementarity(model, energy_export, mu_export, max_grid_energy, dual_bound, f"{p}_comp_export_low")
        self._add_complementarity(model, max_grid_energy - energy_export, nu_export, max_grid_energy, dual_bound, f"{p}_comp_export_up")

        self._add_complementarity(model, energy_charge, mu_charge, max_charge, dual_bound, f"{p}_comp_charge_low")
        self._add_complementarity(model, max_charge - energy_charge, nu_charge, max_charge, dual_bound, f"{p}_comp_charge_up")
        self._add_complementarity(model, energy_discharge, mu_discharge, max_discharge, dual_bound, f"{p}_comp_discharge_low")
        self._add_complementarity(model, max_discharge - energy_discharge, nu_discharge, max_discharge, dual_bound, f"{p}_comp_discharge_up")

        soe_range = max_soe - min_soe
        for s in range(S):
            if s == 0 or (self.settings.end_of_horizon_soc_constraint and s == T):
                continue
            self._add_scalar_complementarity(
                model,
                energy[s] - min_soe,
                mu_soe[s],
                soe_range,
                dual_bound,
                f"{p}_comp_soe_low[{s}]",
            )
            self._add_scalar_complementarity(
                model,
                max_soe - energy[s],
                nu_soe[s],
                soe_range,
                dual_bound,
                f"{p}_comp_soe_up[{s}]",
            )

        return {
            "grid": {
                "energy_import": energy_import,
                "energy_export": energy_export,
            },
            "electrical_storage": {
                "energy_charge": energy_charge,
                "energy_discharge": energy_discharge,
                "energy": energy,
                "soe": energy,
                "soc": soc,
            },
            "duals": {
                "lambda_energy_balance": lam,
                "gamma_storage_energy_dyn": gamma,
                "mu_import": mu_import,
                "nu_import": nu_import,
                "mu_export": mu_export,
                "nu_export": nu_export,
                "mu_charge": mu_charge,
                "nu_charge": nu_charge,
                "mu_discharge": mu_discharge,
                "nu_discharge": nu_discharge,
                "mu_soe": mu_soe,
                "nu_soe": nu_soe,
            },
            "non_shiftable_load": data["non_shiftable_load"],
            "solar_generation": data["solar_generation"],
            "electricity_pricing": data["electricity_pricing"],
            "day_ahead_electricity_pricing": data["day_ahead_electricity_pricing"],
            "prosumer_buy_electricity_pricing": data["prosumer_buy_electricity_pricing"],
            "prosumer_sell_electricity_pricing": data["prosumer_sell_electricity_pricing"],
        }

    def _add_complementarity(self, model: gp.Model, slack_vec: Any, dual_vec: Any, slack_bound: float, dual_bound: float, name: str):
        z = model.addMVar(self.time_steps, vtype=GRB.BINARY, name=f"{name}_binary")
        for t in range(self.time_steps):
            model.addConstr(slack_vec[t] <= slack_bound * z[t], name=f"{name}_slack[{t}]")
            model.addConstr(dual_vec[t] <= dual_bound * (1 - z[t]), name=f"{name}_dual[{t}]")

    @staticmethod
    def _add_scalar_complementarity(model: gp.Model, slack_expr: Any, dual_var: Any, slack_bound: float, dual_bound: float, name: str):
        z = model.addVar(vtype=GRB.BINARY, name=f"{name}_binary")
        model.addConstr(slack_expr <= slack_bound * z, name=f"{name}_slack")
        model.addConstr(dual_var <= dual_bound * (1 - z), name=f"{name}_dual")

    def set_aggregator_objective(self, model: gp.Model, variables: Mapping[str, Any], data: Mapping[str, Mapping[str, np.ndarray]]):
        objective = gp.LinExpr()
        for building in self.buildings:
            prefix = building.name
            grid = variables["buildings"][prefix]["grid"]
            d = data[prefix]
            buy_price = d["prosumer_buy_electricity_pricing"]
            sell_price = d["prosumer_sell_electricity_pricing"]
            for t in range(self.time_steps):
                objective += grid["energy_import"][t] * (buy_price[t] - d["day_ahead_electricity_pricing"][t])
                objective += grid["energy_export"][t] * (d["day_ahead_electricity_pricing"][t] - sell_price[t])
        model.setObjective(objective, GRB.MAXIMIZE)

    # ------------------------------------------------------------------
    # Data preprocessing
    # ------------------------------------------------------------------

    def get_data(self, building: Any) -> Mapping[str, np.ndarray]:
        if self.settings.use_forecast:
            non_shiftable_load = building.energy_simulation.non_shiftable_load_predicted_24h
            solar_irradiance = building.energy_simulation.solar_generation_predicted_24h
            electricity_pricing = building.pricing.electricity_pricing_predicted_24h
        else:
            non_shiftable_load = building.energy_simulation.non_shiftable_load
            solar_irradiance = building.energy_simulation.solar_generation
            electricity_pricing = building.pricing.electricity_pricing

        solar_generation = self.dt * building.pv.get_generation(solar_irradiance)
        da_price = np.asarray(electricity_pricing[: self.time_steps], dtype=float)

        # Time-varying prosumer prices
        buy_price = da_price + float(self.settings.prosumer_retail_import_price)
        sell_price = da_price - float(self.settings.prosumer_retail_export_price)

        # Keep prices in reasonable ranges
        buy_price = np.clip(buy_price, 0.05, 0.45)
        sell_price = np.clip(sell_price, -0.15, 0.25)

        # buy_price = float(self.settings.prosumer_price)
        # sell_price = float(self.settings.prosumer_price - self.settings.prosumer_sell_discount )
        
        return {
            "non_shiftable_load": np.asarray(non_shiftable_load[: self.time_steps], dtype=float),
            "solar_generation": np.asarray(solar_generation[: self.time_steps], dtype=float),
            "electricity_pricing": da_price,
            "day_ahead_electricity_pricing": da_price,
            "prosumer_buy_electricity_pricing": buy_price,
            "prosumer_sell_electricity_pricing": sell_price,
        }

    def get_district_electricity_pricing(self, data: Mapping[str, Mapping[str, np.ndarray]]) -> np.ndarray:
        return np.mean([v['electricity_pricing'] for v in data.values()], axis=0)

    # ------------------------------------------------------------------
    # Solve and extraction
    # ------------------------------------------------------------------

    def optimize(self, model: gp.Model, variables: Mapping[str, Any], metadata: Optional[Mapping[str, Any]] = None) -> OptimizationResult:
        model.optimize()
        result = OptimizationResult(
            status=model.Status,
            status_name=self.get_status_name(model.Status),
            metadata=dict(metadata or {}),
        )

        if model.SolCount == 0:
            return result

        result.objective = float(model.ObjVal)
        result.mip_gap = float(model.MIPGap) if model.IsMIP else None
        result.variables = self.extract_variables(variables)
        return result

    def extract_variables(self, variables: Mapping[str, Any]) -> Mapping[str, Any]:
        extracted: Dict[str, Any] = {}
        for key, value in variables.items():
            if isinstance(value, Mapping):
                extracted[key] = self.extract_variables(value)
            elif isinstance(value, np.ndarray):
                extracted[key] = value.copy()
            elif hasattr(value, "X"):
                extracted[key] = value.X.copy()
            else:
                extracted[key] = value
        return extracted

    # ------------------------------------------------------------------
    # Episode info and persistence
    # ------------------------------------------------------------------

    def get_episode_info(self) -> pd.DataFrame:
        records = []
        horizon = self.time_steps

        aggregator_result = self.optimization_results.get("aggregator")

        # ------------------------------------------------------------
        # Aggregator mode: collect district/aggregator-level result
        # ------------------------------------------------------------
        if aggregator_result is not None and aggregator_result.solved:
            aggregator_grid = aggregator_result.variables["aggregator_grid"]

            aggregator_data = {
                "episode": [self.episode] * horizon,
                "episode_start_time_step": [self.episode_tracker.episode_start_time_step] * horizon,
                "episode_end_time_step": [self.episode_tracker.episode_end_time_step] * horizon,
                "time_step": list(range(horizon)),

                # Aggregator identifier
                "level": ["aggregator"] * horizon,
                "building_index": [-1] * horizon,
                "building_name": ["aggregator"] * horizon,

                # Solver/result metadata
                "optimization_status": [aggregator_result.status_name] * horizon,
                "optimization_objective": [aggregator_result.objective] * horizon,
                "optimization_mip_gap": [aggregator_result.mip_gap] * horizon,

                # Aggregator grid result
                "aggregator_energy_import": aggregator_grid["energy_import"],
                "aggregator_energy_export": aggregator_grid["energy_export"],
                "aggregator_net_electricity_consumption": (
                    aggregator_grid["energy_import"] - aggregator_grid["energy_export"]
                ),

                # Building-level fields are not applicable for the aggregator row
                "day_ahead_electricity_pricing": [np.nan] * horizon,
                "energy_import": [np.nan] * horizon,
                "energy_export": [np.nan] * horizon,
                "solar_generation": [np.nan] * horizon,
                "non_shiftable_load_electricity_consumption": [np.nan] * horizon,
                "electrical_storage_charge": [np.nan] * horizon,
                "electrical_storage_discharge": [np.nan] * horizon,
                "day_ahead_electrical_storage_soc": [np.nan] * horizon,
                "day_ahead_electrical_storage_soe": [np.nan] * horizon,
                "day_ahead_electrical_storage_electricity_consumption": [np.nan] * horizon,
                "day_ahead_net_electricity_consumption": (
                    aggregator_grid["energy_import"] - aggregator_grid["energy_export"]
                ),
                "day_ahead_net_electricity_consumption_cost": [np.nan] * horizon,
            }

            records.append(pd.DataFrame(aggregator_data))

        # ------------------------------------------------------------
        # Building-level results
        # Works for both:
        #   1. aggregator mode: result.variables["buildings"][building.name]
        #   2. building mode: self.optimization_results[building.name].variables
        # ------------------------------------------------------------
        for b_i, building in enumerate(self.buildings):
            if aggregator_result is not None and aggregator_result.solved:
                variables = aggregator_result.variables["buildings"][building.name]
                result_for_metadata = aggregator_result
            else:
                single_result = self.optimization_results.get(building.name)

                if single_result is None or not single_result.solved:
                    continue

                variables = single_result.variables
                result_for_metadata = single_result

            grid = variables["grid"]
            electrical_storage = variables["electrical_storage"]

            energy_charge = electrical_storage["energy_charge"]
            energy_discharge = electrical_storage["energy_discharge"]

            data = {
                "episode": [self.episode] * horizon,
                "episode_start_time_step": [self.episode_tracker.episode_start_time_step] * horizon,
                "episode_end_time_step": [self.episode_tracker.episode_end_time_step] * horizon,
                "time_step": list(range(horizon)),

                # Building identifier
                "level": ["building"] * horizon,
                "building_index": [b_i] * horizon,
                "building_name": [building.name] * horizon,

                # Solver/result metadata
                "optimization_status": [result_for_metadata.status_name] * horizon,
                "optimization_objective": [result_for_metadata.objective] * horizon,
                "optimization_mip_gap": [result_for_metadata.mip_gap] * horizon,

                # Aggregator-level fields are not applicable for building rows
                "aggregator_energy_import": [np.nan] * horizon,
                "aggregator_energy_export": [np.nan] * horizon,
                "aggregator_net_electricity_consumption": [np.nan] * horizon,

                # Building-level result
                "day_ahead_electricity_pricing": variables["day_ahead_electricity_pricing"],
                "energy_import": grid["energy_import"],
                "energy_export": grid["energy_export"],
                "solar_generation": variables["solar_generation"],
                "non_shiftable_load_electricity_consumption": variables["non_shiftable_load"],
                "electrical_storage_charge": energy_charge,
                "electrical_storage_discharge": energy_discharge,
                "day_ahead_electrical_storage_soc": electrical_storage["soc"][:horizon],
                "day_ahead_electrical_storage_soe": electrical_storage["soe"][:horizon],
                "day_ahead_electrical_storage_electricity_consumption": energy_charge - energy_discharge,
                "day_ahead_net_electricity_consumption": grid["energy_import"] - grid["energy_export"],
                "day_ahead_net_electricity_consumption_cost": (
                    variables["day_ahead_electricity_pricing"] * grid["energy_import"]
                    - variables["day_ahead_electricity_pricing"] * grid["energy_export"]
                ),
            }

            lengths = {key: len(value) for key, value in data.items()}
            different_lengths = {
                key: length for key, length in lengths.items()
                if length != horizon
            }

            if different_lengths:
                raise ValueError(
                    f"Different array lengths for building {building.name}: "
                    f"{different_lengths}; expected {horizon}."
                )

            records.append(pd.DataFrame(data))

        return pd.concat(records, ignore_index=True) if records else pd.DataFrame()

    def save_info(self, dataset_name: str, df_episodes: pd.DataFrame | None = None, columns: Sequence[str] | None = None):
        if df_episodes is None:
            df_episodes = self.episode_info

        if columns is None:
            columns = [
                "day_ahead_net_electricity_consumption",
                "day_ahead_net_electricity_consumption_cost",
                "day_ahead_electrical_storage_electricity_consumption",
                "day_ahead_electrical_storage_soc",
            ]

        schema = DataSet.get_schema(dataset_name)
        root_directory = schema["root_directory"]

        for building_name, df_building in df_episodes.groupby("building_name"):
            if building_name == "aggregator":
                continue

            filename = schema["buildings"][building_name]["energy_simulation"]
            filepath = os.path.join(root_directory, filename)
            building_data = pd.read_csv(filepath)
            absolute_time_steps = df_building["episode_start_time_step"].astype(int) + df_building["time_step"].astype(int)

            for column in columns:
                if column not in building_data.columns:
                    building_data[column] = pd.NA
                building_data.loc[absolute_time_steps, column] = df_building[column].to_numpy()

            building_data.to_csv(filepath, index=False)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _aggregator_grid_max_energy(self) -> float:
        nominal = self.settings.aggregator_grid_nominal_power
        if nominal is None:
            nominal = self.settings.grid_nominal_power * len(self.buildings)
        return nominal * self.dt

    @staticmethod
    def _safe_prefix(prefix: str) -> str:
        return "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in prefix)

    def _get_mode(self, mode: str) -> str:
        mode = mode.lower()
        if mode in {"building", "individual", "each"}:
            return "building"
        if mode in {"district", "joint", "central", "aggregator"}:
            return "aggregator"
        raise ValueError("mode must be one of {'building', 'district', 'aggregator'}.")

    def _get_building_metadata(self) -> List[Mapping[str, Any]]:
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        if hasattr(wrapped, "get_metadata"):
            return wrapped.get_metadata().get("buildings", [])
        return [{"name": b.name} for b in self.buildings]

    def _get_action_names(self) -> List[List[str]]:
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        return getattr(wrapped, "action_names", [["electrical_storage"] for _ in self.buildings])

    def _get_observation_names(self) -> List[List[str]]:
        wrapped = self.env.unwrapped if hasattr(self.env, "unwrapped") else self.env
        return getattr(wrapped, "observation_names", [[] for _ in self.buildings])

    @staticmethod
    def get_status_name(status: int) -> str:
        status_map = {
            GRB.OPTIMAL: "OPTIMAL",
            GRB.TIME_LIMIT: "TIME_LIMIT",
            GRB.INFEASIBLE: "INFEASIBLE",
            GRB.UNBOUNDED: "UNBOUNDED",
            GRB.INF_OR_UNBD: "INF_OR_UNBD",
            GRB.SUBOPTIMAL: "SUBOPTIMAL",
        }
        return status_map.get(status, f"STATUS_{status}")
