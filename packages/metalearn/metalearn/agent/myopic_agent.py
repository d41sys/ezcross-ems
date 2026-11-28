"""One-step battery/market optimization through AggregatorEnv's scalar action.

Uses only the current physical observation and live battery state. Dispatch
follows the environment's proportional allocation, including heterogeneous
batteries. No expert-agent functions or future scenario data are used.
"""
import gurobipy as gp
from gurobipy import GRB
import numpy as np

from metalearn.env.aggregator_env import AggregatorEnv


class MyopicAgent:
    def __init__(self, env: AggregatorEnv):
        self.env = env

    def predict(self, observation=None, deterministic=True):
        """Return (action, None), as expected by evaluate_policy and SB3.

        The argument may be normalized; optimization always reads env.observation.
        SOC initialization/restoration belongs to the environment and evaluator.
        A training-only terminal penalty applies on the last step, without lookahead.
        """
        env = self.env
        if env.observation is None or env._done:
            raise RuntimeError("Reset the environment before calling predict().")
        current = dict(zip(env.observation_names, env.observation))
        up, down = float(current["flexibility_up"]), float(current["flexibility_down"])
        baseline = env.net_electricity_consumption_without_storage
        committed = env.day_ahead_net_electricity_consumption
        bounds = env._battery_bounds()
        settings = env.settings

        with gp.Model("myopic") as model:
            model.Params.OutputFlag = int(settings.verbose)
            model.Params.TimeLimit = settings.time_limit
            if settings.mip_gap is not None:
                model.Params.MIPGap = settings.mip_gap

            charge = model.addVar(lb=0, ub=down, name="charge")
            discharge = model.addVar(lb=0, ub=up, name="discharge")
            charging = model.addVar(vtype=GRB.BINARY, name="charging")
            model.addConstr(charge <= down * charging)
            model.addConstr(discharge <= up * (1 - charging))
            net = model.addVar(
                lb=-min(env.grid_export_limit, GRB.INFINITY),
                ub=min(env.grid_import_limit, GRB.INFINITY), name="net_energy",
            )
            # Current-step PV only; each building can curtail up to its availability.
            curtailment = []
            for name, data in env.data.items():
                solar_generation = model.addVar(lb=0, ub=float(data.pv[0]),
                                               name=f"{name}_solar_generation")
                curtailment.append(float(data.pv[0]) - solar_generation)
            model.addConstr(net == baseline + sum(curtailment) + charge - discharge)

            penalty = 0.0
            for (name, battery), (lower, upper) in zip(env.batteries.items(), bounds):
                # Match step(): allocate by each battery's available directional energy.
                allocated_charge = charge * (upper / down if down > 0 else 0.0)
                allocated_discharge = discharge * (-lower / up if up > 0 else 0.0)
                energy = model.addVar(lb=battery.capacity * battery.min_soc,
                                      ub=battery.capacity, name=f"{name}_energy")
                model.addConstr(energy == battery.energy
                                + battery.efficiency * allocated_charge
                                - allocated_discharge / battery.efficiency)
                if (not env._evaluation and env.operating_mode != "ImbalanceVolume"
                        and env.time_step == env.time_steps - 1
                        and settings.terminal_soc_penalty > 0):
                    error = model.addVar(lb=0, name=f"{name}_terminal_error")
                    model.addConstr(error >= energy - battery.initial_energy)
                    model.addConstr(error >= battery.initial_energy - energy)
                    penalty += settings.terminal_soc_penalty * env.terminal_penalty_weight * error

            balancing_up, balancing_down = env._balancing_limits()

            # Both markets must have the same deviation sign, as in the expert.
            surplus = model.addVar(vtype=GRB.BINARY, name="surplus")
            markets = []
            for name, positive_limit, negative_limit in (
                ("imbalance", env.imbalance_market_limit, env.imbalance_market_limit),
                ("balancing", balancing_up, balancing_down),
            ):
                positive = model.addVar(lb=0, ub=min(positive_limit, GRB.INFINITY),
                                        name=f"{name}_positive")
                negative = model.addVar(lb=0, ub=min(negative_limit, GRB.INFINITY),
                                        name=f"{name}_negative")
                model.addGenConstrIndicator(surplus, True, negative == 0)
                model.addGenConstrIndicator(surplus, False, positive == 0)
                markets.extend((positive, negative))
            long, short, balancing_up, balancing_down = markets
            model.addConstr(committed - net == long - short + balancing_up - balancing_down)
            if env.operating_mode == "ImbalanceVolume":
                model.setObjective(long + short, GRB.MINIMIZE)
            else:
                profit = float(current["price_surplus"]) * long - float(current["price_shortage"]) * short
                if env.operating_mode == "MultiMarketCost":
                    profit += (float(current["price_dispatch_up"]) * balancing_up
                               - float(current["price_dispatch_down"]) * balancing_down)
                model.setObjective(profit - penalty, GRB.MAXIMIZE)
            model.optimize()
            if model.Status != GRB.OPTIMAL:
                raise RuntimeError(f"Myopic optimization failed: status={model.Status}.")
            dispatch = float(charge.X - discharge.X)

        if env.normalize:
            limit = down if dispatch >= 0 else up
            if env.operating_mode == "ImbalanceVolume":
                limit = min(limit, abs(env.initial_deviation))
            action = dispatch / limit if limit > 0 else 0.0
        else:
            action = dispatch
        return np.clip(np.array([action]), env.action_space.low, env.action_space.high), None
