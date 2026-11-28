import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

import numpy as np
import pandas as pd
import gurobipy as gp
from gurobipy import GRB

from .base import Agent

LOGGER = logging.getLogger(__name__)


@dataclass
class AgentSettings:
    time_limit: float = 30.0
    verbose: bool = False
    grid_nominal_power: float = 100.0
    imbalance_big_m: float = 1.0e6
    use_forecast: bool = False
    fallback_action: float = 0.0


@dataclass
class OptimizationResult:
    solved: bool
    status: int
    status_name: str
    objective: Optional[float]
    variables: Mapping[str, Any]

class BauAgent(Agent):
    """
    One-step optimization agent.

    At each environment timestep, this agent:
    1. reads the current building state,
    2. solves a one-step optimization problem,
    3. extracts optimal device electricity consumption,
    4. converts optimized energy values to normalized MetaLearn actions,
    5. returns the action vector expected by env.step().
    """

    def __init__(
        self,
        env,
        settings: Optional[AgentSettings] = None,
        **kwargs: Any,
    ):
        self.settings = settings or AgentSettings()
        super().__init__(env, **kwargs)

    def predict(
        self,
        observations: List[List[float]],
        deterministic: bool = None,
    ) -> List[List[float]]:

        if self.env.unwrapped.central_agent:
            central_actions = []

            for building in self.env.unwrapped.buildings:
                central_actions.extend(self.optimize_building_actions(building))

            actions = [central_actions]

        else:
            actions = [
                self.optimize_building_actions(building)
                for building in self.env.unwrapped.buildings
            ]

        self.actions = actions
        self.next_time_step()

        return actions

    # ------------------------------------------------------------------
    # Building-level action optimization
    # ------------------------------------------------------------------

    def optimize_building_actions(self, building) -> List[float]:
        data = self.get_data(building)

        actions = []
        for action_name in building.active_actions:

            if action_name == "electrical_storage":
                energy = data['day_ahead_electrical_storage_electricity_consumption']

                action = self.electrical_storage_energy_to_action(
                    electrical_storage=building.electrical_storage,
                    action_energy=energy,
                )

            else:
                # Future extension point:
                # cooling_storage, heating_storage, dhw_storage,
                # cooling_device, heating_device, etc.
                action = self.settings.fallback_action

            actions.append(float(action))
            
        return actions

    # ------------------------------------------------------------------
    # Preprocessing and action conversion
    # ------------------------------------------------------------------

    def get_data(self, building: Any) -> Mapping[str, np.ndarray]:
        """Return horizon-aligned arrays used by the optimizer."""

        time_step = building.time_step

        if self.settings.use_forecast:
            non_shiftable_load = building.energy_simulation.non_shiftable_load_predicted_1h[time_step]
            solar_irradiance = building.energy_simulation.solar_generation_predicted_1h[time_step]
            price_shortage = building.pricing.price_shortage_predicted_1h[time_step]
            price_surplus = building.pricing.price_surplus_predicted_1h[time_step]
        else:
            non_shiftable_load = building.energy_simulation.non_shiftable_load[time_step]
            solar_irradiance = building.energy_simulation.solar_generation[time_step]
            price_shortage = building.pricing.price_shortage[time_step]
            price_surplus = building.pricing.price_surplus[time_step]

        day_ahead_net_electricity_consumption = building.energy_simulation.day_ahead_net_electricity_consumption[time_step]
        day_ahead_electrical_storage_electricity_consumption = building.energy_simulation.day_ahead_electrical_storage_electricity_consumption[time_step]

        solar_generation = self.dt * building.pv.get_generation(solar_irradiance)

        return {
            "day_ahead_net_electricity_consumption": float(day_ahead_net_electricity_consumption),
            "non_shiftable_load": float(non_shiftable_load),
            "solar_generation": float(solar_generation),
            "day_ahead_electrical_storage_electricity_consumption": float(day_ahead_electrical_storage_electricity_consumption),
            "price_shortage": float(price_shortage),
            "price_surplus": float(price_surplus),
        }

    @staticmethod
    def get_status_name(status: int) -> str:
        status_map = {
            GRB.OPTIMAL: "OPTIMAL",
            GRB.INFEASIBLE: "INFEASIBLE",
            GRB.UNBOUNDED: "UNBOUNDED",
            GRB.TIME_LIMIT: "TIME_LIMIT",
            GRB.SUBOPTIMAL: "SUBOPTIMAL",
        }

        return status_map.get(status, f"STATUS_{status}")

    # ------------------------------------------------------------------
    # Action conversion
    # ------------------------------------------------------------------
    def electrical_storage_energy_to_action(self, electrical_storage, action_energy: float) -> float:

        action = action_energy / electrical_storage.capacity

        return float(np.clip(action, -1.0, 1.0))