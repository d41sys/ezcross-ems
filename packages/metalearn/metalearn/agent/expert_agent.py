"""Daily perfect-foresight optimization against committed day-ahead consumption.

Uses the same fixed battery model, power limits, settlement signs and soft
terminal penalty as AggregatorEnv. solve(initial_energy=...) supports continuous
operation without mutating the scenario source or its building histories.
"""

from dataclasses import dataclass, field, replace
from typing import Any, Dict, Mapping, Optional

import gurobipy as gp
import numpy as np
from gurobipy import GRB

from metalearn.metalearn import MetaLearnEnv
from metalearn.utils.util_optimizer import (
    OptimizerSettings, BuildingData, get_data, energy_limit, normalize_mode,
    battery_from_building,
)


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


class ExpertAgent:
    """Optimize actual operation against the committed day-ahead schedule."""

    def __init__(
        self,
        env: MetaLearnEnv,
        settings: Optional[OptimizerSettings] = None,
        *,
        operating_mode: str = "MultiMarketCost",
    ) -> None:
        self.env = getattr(env, "unwrapped", env)
        modes = ("ImbalanceVolume", "ImbalanceCost", "MultiMarketCost")
        if operating_mode not in modes:
            raise ValueError(f"operating_mode must be one of {modes}.")
        self.operating_mode = operating_mode
        settings = settings if settings is not None else OptimizerSettings()
        # Limits are powers (kW); _add_market converts them to step energy.
        grid_limit = settings.grid_import_nominal_power
        if grid_limit is None:
            grid_limit = settings.aggregator_grid_nominal_power
        battery_power = sum(battery_from_building(b).nominal_power
                            for b in self.env.buildings)
        self.settings = replace(
            settings, intraday_market_limit=0, imbalance_market_limit=grid_limit,
            balancing_market_limit=(battery_power if operating_mode == "MultiMarketCost" else 0),
        )
        self.results: Dict[str, OptimizationResult] = {}

        names = [building.name for building in self.env.buildings]
        if not names:
            raise ValueError("MetaLearnEnv must contain at least one building.")
        if len(names) != len(set(names)):
            raise ValueError("Building names must be unique.")

    def reset(self) -> None:
        """Clear cached schedules; operating energy is supplied to solve()."""
        self.results = {}

    def predict(
        self,
        observations: Optional[Any] = None,
        deterministic: bool = True,
        mode: Optional[str] = None,
    ) -> Mapping[str, OptimizationResult]:
        """Compatibility entry point; equivalent to :meth:`solve`."""

        _ = observations, deterministic
        return self.solve(mode)

    def solve(self, mode: Optional[str] = None, *, initial_energy=None
              ) -> Mapping[str, OptimizationResult]:
        """Solve the current horizon using optional carried energy by building name.

        Values are kWh, not SOC fractions. The terminal target remains the source
        building's configured initial energy, matching continuous DRL evaluation.
        """
        mode = normalize_mode(mode or self.settings.scheduling_mode)
        start = int(self.env.time_step)
        remaining = int(self.env.time_steps) - start
        horizon = min(self.settings.time_steps or remaining, remaining)
        if horizon <= 0:
            raise ValueError("No time steps remain in the current episode.")

        data = {
            building.name: get_data(building, start, horizon)
            for building in self.env.buildings
        }
        self.terminal_energy = {
            name: item.battery_initial_energy for name, item in data.items()
        }
        if initial_energy is not None:
            if set(initial_energy) != set(data):
                raise ValueError("Carried battery energy must cover exactly the selected buildings.")
            for name, item in data.items():
                energy = float(initial_energy[name])
                minimum = item.battery_capacity * item.battery_min_soc
                if (not np.isfinite(energy) or energy < minimum - 1e-6
                        or energy > item.battery_capacity + 1e-6):
                    raise ValueError(f"Invalid carried battery energy for {name}.")
                # Snap solver roundoff at physical bounds; preserve all other energy.
                energy = float(np.clip(energy, minimum, item.battery_capacity))
                data[name] = replace(item, battery_initial_energy=energy)
        self.results = (
            {name: self._solve_building(item) for name, item in data.items()}
            if mode == "building"
            else {"aggregator": self._solve_aggregator(data)}
        )
        return self.results

    def _solve_building(self, data: BuildingData) -> OptimizationResult:
        model = self._set_model(f"expert_{data.name}")
        grid = self._add_grid(
            model,
            data.name,
            self.settings.grid_import_nominal_power,
            self.settings.grid_export_nominal_power,
            data.horizon,
        )
        building = self._add_building(model, data)
        model.addConstr(
            grid["import"] - grid["export"] == building["net_electricity_consumption"],
            name=f"{data.name}_grid_balance",
        )
        market = self._add_market(
            model, data.name, data, building["net_electricity_consumption"],
        )
        self._set_objective(model, market, {data.name: building})
        return self._optimize(
            model,
            {"grid": grid, "market": market, "buildings": {data.name: building}},
            {"mode": "building", "building": data.name},
        )

    def _solve_aggregator(
        self,
        data: Mapping[str, BuildingData],
    ) -> OptimizationResult:
        model = self._set_model("expert_aggregator")
        horizon = next(iter(data.values())).horizon

        grid = self._add_grid(
            model,
            "aggregator",
            (self.settings.grid_import_nominal_power
             if self.settings.grid_import_nominal_power is not None
             else self.settings.aggregator_grid_nominal_power),
            (self.settings.grid_export_nominal_power
             if self.settings.grid_export_nominal_power is not None
             else self.settings.aggregator_grid_nominal_power),
            horizon,
        )

        buildings = {
            name: self._add_building(model, item) for name, item in data.items()
        }

        for t in range(horizon):
            model.addConstr(
                grid["import"][t] - grid["export"][t]
                == gp.quicksum(item["net_electricity_consumption"][t] for item in buildings.values()),
                name=f"aggregator_grid_balance[{t}]",
            )

        reference = self._common_market_data(data)
        market = self._add_market(
            model, "aggregator", reference, grid["import"] - grid["export"]
        )
        self._set_objective(model, market, buildings)
        return self._optimize(
            model,
            {"grid": grid, "market": market, "buildings": buildings},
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
        import_nominal_power: Optional[float],
        export_nominal_power: Optional[float],
        horizon: int,
    ) -> Dict[str, gp.MVar]:
        import_limit = min(energy_limit(import_nominal_power, self.env.dt), GRB.INFINITY)
        export_limit = min(energy_limit(export_nominal_power, self.env.dt), GRB.INFINITY)

        energy_import = model.addMVar(
            horizon,
            lb=0.0,
            ub=import_limit,
            name=f"{prefix}_import",
        )
        energy_export = model.addMVar(
            horizon,
            lb=0.0,
            ub=export_limit,
            name=f"{prefix}_export",
        )
        is_importing = model.addMVar(
            horizon,
            vtype=GRB.BINARY,
            name=f"{prefix}_is_importing",
        )
        for t in range(horizon):
            model.addGenConstrIndicator(
                is_importing[t],
                True,
                energy_export[t] == 0.0,
            )
            model.addGenConstrIndicator(
                is_importing[t],
                False,
                energy_import[t] == 0.0,
            )
        return {
            "import": energy_import,
            "export": energy_export,
            "is_importing": is_importing,
        }

    def _add_building(self, model: gp.Model, data: BuildingData) -> Dict[str, Any]:
        """Add load, PV, and BESS constraints."""

        limit = data.battery_power * float(self.env.dt)
        minimum = data.battery_min_soc * data.battery_capacity
        charge = model.addMVar(
            data.horizon, lb=0.0, ub=limit, name=f"{data.name}_charge"
        )
        discharge = model.addMVar(
            data.horizon, lb=0.0, ub=limit, name=f"{data.name}_discharge"
        )
        is_charging = model.addMVar(
            data.horizon, vtype=GRB.BINARY, name=f"{data.name}_is_charging"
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
            data.horizon, lb=-GRB.INFINITY, name=f"{data.name}_net_electricity_consumption"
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
        # Match AggregatorEnv: soft daily penalty in cost modes, never a hard reset.
        terminal_target = self.terminal_energy[data.name]
        terminal_penalty = 0.0
        if (self.operating_mode != "ImbalanceVolume"
                and self.settings.terminal_soc_penalty > 0):
            error = model.addVar(lb=0.0, name=f"{data.name}_terminal_energy_error")
            model.addConstr(error >= energy[-1] - terminal_target)
            model.addConstr(error >= terminal_target - energy[-1])
            terminal_penalty = self.settings.terminal_soc_penalty * error
        model.addConstr(net_electricity_consumption == data.load - solar_generation + charge - discharge)

        return {
            "non_shiftable_load": data.load,
            "solar_generation": solar_generation,
            "net_electricity_consumption": net_electricity_consumption,
            "terminal_soc_penalty": terminal_penalty,
            "battery": {
                "capacity": data.battery_capacity,
                "charge": charge,
                "discharge": discharge,
                "energy": energy,
                "terminal_target_energy": terminal_target,
            },
        }


    def _add_market(
        self,
        model: gp.Model,
        prefix: str,
        data: BuildingData,
        net_electricity_consumption: Any,
    ) -> Dict[str, Any]:
        """Add balancing and imbalance allocation; intraday is disabled."""

        horizon = data.horizon
        battery_limit = data.battery_power * float(self.env.dt)
        balancing_limit = min(energy_limit(self.settings.balancing_market_limit, self.env.dt),
                              battery_limit, GRB.INFINITY)
        imbalance_limit = min(energy_limit(self.settings.imbalance_market_limit, self.env.dt),
                              GRB.INFINITY)

        def exclusive_pair(name: str, limit: float) -> Dict[str, gp.MVar]:
            positive = model.addMVar(
                horizon, lb=0.0, ub=limit, name=f"{prefix}_{name}_positive"
            )
            negative = model.addMVar(
                horizon, lb=0.0, ub=limit, name=f"{prefix}_{name}_negative"
            )
            binary = model.addMVar(
                horizon, vtype=GRB.BINARY, name=f"{prefix}_{name}_binary"
            )
            for t in range(horizon):
                model.addGenConstrIndicator(binary[t], True, negative[t] == 0.0)
                model.addGenConstrIndicator(binary[t], False, positive[t] == 0.0)
            return {"positive": positive, "negative": negative, "binary": binary}

        balancing = exclusive_pair("balancing", balancing_limit)
        imbalance = exclusive_pair("imbalance", imbalance_limit)
        # With intraday disabled, both markets follow the same deviation sign.
        model.addConstr(
            balancing["binary"] == imbalance["binary"],
            name=f"{prefix}_market_direction",
        )
        day_ahead_net_electricity_consumption = data.day_ahead_net_energy

        model.addConstr(
            day_ahead_net_electricity_consumption - net_electricity_consumption
            == imbalance["positive"] - imbalance["negative"]
            + balancing["positive"] - balancing["negative"],
            name=f"{prefix}_market_energy_balance",
        )

        for t, state in enumerate(data.regulation_state):
            if state == 1:
                model.addConstr(
                    balancing["negative"][t] == 0.0,
                    name=f"{prefix}_no_downward_balancing[{t}]",
                )
            elif state == -1:
                model.addConstr(
                    balancing["positive"][t] == 0.0,
                    name=f"{prefix}_no_upward_balancing[{t}]",
                )
            elif state == 0:
                model.addConstr(
                    balancing["positive"][t] == 0.0,
                    name=f"{prefix}_no_upward_balancing[{t}]",
                )
                model.addConstr(
                    balancing["negative"][t] == 0.0,
                    name=f"{prefix}_no_downward_balancing[{t}]",
                )

        return {
            "day_ahead_net_electricity_consumption": day_ahead_net_electricity_consumption,
            "net_electricity_consumption": net_electricity_consumption,
            "price_dispatch_up": data.balancing_up_price,
            "price_dispatch_down": data.balancing_down_price,
            "regulation_state": data.regulation_state,
            "price_surplus": data.price_surplus,
            "price_shortage": data.price_shortage,
            "balancing": balancing,
            "imbalance": imbalance,
        }

    @staticmethod
    def _common_market_data(data: Mapping[str, BuildingData]) -> BuildingData:
        """Return common portfolio prices and aggregate the day-ahead commitment."""

        items = list(data.values())
        reference = items[0]
        for item in items[1:]:
            for field_name in (
                "balancing_up_price",
                "balancing_down_price",
                "price_surplus",
                "price_shortage",
                "regulation_state",
            ):
                if not np.allclose(
                    getattr(item, field_name), getattr(reference, field_name)
                ):
                    raise ValueError(
                        f"All buildings must use common {field_name} values."
                    )

        return replace(
            reference, name="aggregator",
            day_ahead_net_energy=np.sum([item.day_ahead_net_energy for item in items], axis=0),
            battery_power=sum(item.battery_power for item in items),
        )

    def _set_objective(self, model: gp.Model, market: Mapping[str, Any],
                       buildings: Mapping[str, Any]) -> None:
        """Select imbalance volume or market profit over the full horizon."""

        if self.operating_mode == "ImbalanceVolume":
            model.setObjective(
                gp.quicksum(
                    market["imbalance"]["positive"][t]
                    + market["imbalance"]["negative"][t]
                    for t in range(len(market["day_ahead_net_electricity_consumption"]))
                ),
                GRB.MINIMIZE,
            )
            return

        model.setObjective(
            gp.quicksum(
                float(market["price_surplus"][t])
                * market["imbalance"]["positive"][t]
                - float(market["price_shortage"][t])
                * market["imbalance"]["negative"][t]
                + float(market["price_dispatch_up"][t])
                * market["balancing"]["positive"][t]
                - float(market["price_dispatch_down"][t])
                * market["balancing"]["negative"][t]
                for t in range(len(market["day_ahead_net_electricity_consumption"]))
            ) - gp.quicksum(item["terminal_soc_penalty"] for item in buildings.values()),
            GRB.MAXIMIZE,
        )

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
                metadata={**metadata, "operating_mode": self.operating_mode},
            )

            if model.SolCount > 0:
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

    def _derive(self, variables: Dict[str, Any]) -> Dict[str, Any]:
        """Compute physical/financial reporting from the extracted schedule."""
        market = variables["market"]
        balancing, imbalance = market["balancing"], market["imbalance"]
        market["real_time_profit"] = (
            market["price_dispatch_up"] * balancing["positive"]
            - market["price_dispatch_down"] * balancing["negative"]
            + market["price_surplus"] * imbalance["positive"]
            - market["price_shortage"] * imbalance["negative"]
        )
        horizon = len(market["day_ahead_net_electricity_consumption"])
        market["terminal_energy_error"] = np.zeros(horizon)
        for building in variables["buildings"].values():
            battery = building["battery"]
            battery["energy_balance"] = battery["charge"] - battery["discharge"]
            capacity = float(battery["capacity"])
            battery["soc"] = (battery["energy"] / capacity if capacity > 0
                              else np.zeros_like(battery["energy"]))
            market["terminal_energy_error"][-1] += abs(
                battery["energy"][-1] - battery["terminal_target_energy"]
            )
        market["terminal_soc_penalty"] = (
            market["terminal_energy_error"] * self.settings.terminal_soc_penalty
            if self.operating_mode != "ImbalanceVolume"
            else np.zeros(horizon)
        )
        market["reward"] = (
            -(imbalance["positive"] + imbalance["negative"])
            if self.operating_mode == "ImbalanceVolume" else market["real_time_profit"]
        ) - market["terminal_soc_penalty"]
        return variables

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
