from dataclasses import replace
from typing import Mapping, Optional, Union

import gymnasium as gym
from gymnasium import spaces
import gurobipy as gp
from gurobipy import GRB
import numpy as np

from metalearn.metalearn import MetaLearnEnv
from ..utils.util_optimizer import (
    OptimizerSettings,
    ObservationNormalizer,
    battery_from_building,
    energy_limit,
    normalize_mode,
    get_data,
)


class AggregatorEnv(gym.Env):
    """Battery control followed by one-step balancing/imbalance allocation.

    Assumptions:
        - Current input data and prices are available before the decision.
        - Eligible balancing energy is accepted.
        - Intraday trading is disabled.
        - Energy: kWh/timestep; prices: EUR/kWh; settings limits: kW.
        - MetaLearnEnv selects scenarios; this environment owns battery state
          and an episode-relative cursor. Do not concurrently step meta_env.
        - Only non-shiftable load, PV and batteries are modeled.
        - After battery dispatch, PV is optimized between zero and available
          generation using the same settlement objective as the expert.
        - central_agent=False with multiple buildings exposes building-major
          local observation blocks and one battery action per building. The
          reward is the portfolio reward, not a sum of local objectives.
          Grid/market limits apply to the portfolio; batteries have local limits.
          Optimized PV curtailment is allocated in proportion to available PV.
        - soc_init_mode controls training starts; evaluation uses configured
          initial SOC once and then carries battery energy across episodes.
        - A configured terminal SOC penalty applies to cost-mode training only;
          it never changes reset or evaluation SOC.

    Observations:
        OBSERVATIONS defines the full, fixed 12-feature normalizer order.
        Variant 1 includes DA/net/deviation, 2 includes DA/net, and 3 includes
        deviation only. Variant 4 removes battery energy from variant 3;
        variant 5 removes directional flexibility from variant 3. Time and
        mode-relevant prices are retained.
        The pre-control consumption
        observation is non-shiftable load minus PV, without battery dispatch.
        Observations use available PV; step results use dispatched PV.

        With normalize=True, pass an ObservationNormalizer fitted outside this
        environment on training data only. Share it across modes only for the same
        portfolio, timestep duration, episode length and feature order. It scales features
        independently, so selecting a subset after scaling is valid. It is never
        refitted during reset or evaluation. Bounds alone cannot verify dataset
        provenance; the workflow must save/check the training configuration.

        observation holds the selected physical values; normalized_observation
        holds values clipped to [-1, 1], or None when normalize=False. reset/step
        return the selected scale as float32. Normalized actions in [-1, 1] select
        a fraction of available flexibility in cost modes and a fraction of the
        current imbalance correction in volume mode. Unnormalized actions are kWh/step,
        positive for charging and negative for discharging. step info contains
        named snapshots of the PRE-ACTION state; the returned observation is the NEXT state.
        At termination both attributes are None and the returned zero vector
        is a placeholder. No observation is read beyond the episode boundary.
        For local control, info['devices'] records individual actions and PV;
        the portfolio 'action' is the equivalent total flexibility fraction
        (or total requested kWh with normalize=False), not an actor output.

    Interface changes:
        Use observation_names for active feature labels (OBSERVATIONS stays full).
        info keys day_ahead_net_energy, net_load and real_time_energy are replaced
        by day_ahead_net_electricity_consumption,
        net_electricity_consumption_without_storage and net_electricity_consumption.
        BuildingData/ObservationNormalizer retain their existing internal names.
    """

    metadata = {"render_modes": []}
    VOLUME_ACTION_MAPPING = "deviation_fraction_v1"

    OBSERVATIONS = (
        "time_step",
        "day_ahead_net_electricity_consumption",
        "net_electricity_consumption_without_storage",
        "battery_energy",
        "initial_deviation",
        "flexibility_up",
        "flexibility_down",
        "price_surplus",
        "price_shortage",
        "price_dispatch_up",
        "price_dispatch_down",
        "regulation_state",
    )

    def __init__(
        self,
        meta_env: MetaLearnEnv,
        settings: Optional[OptimizerSettings] = None,
        *,
        normalizer: Optional[ObservationNormalizer] = None,
        normalize: bool = True,
        central_agent: bool = True,
        observation_variant: int = 1,
        soc_init_mode: str = "mixed",
        operating_mode: str = "MultiMarketCost",
        terminal_penalty_weight: Union[float, Mapping[str, float]] = 1.0,
    ):
        super().__init__()

        self.meta_env = getattr(meta_env, "unwrapped", meta_env)
        self.central_agent = central_agent or len(self.meta_env.buildings) == 1
        if observation_variant not in (1, 2, 3, 4, 5):
            raise ValueError("observation_variant must be 1, 2, 3, 4 or 5.")
        self.observation_variant = observation_variant
        self._evaluation = False
        modes = ("ImbalanceVolume", "ImbalanceCost", "MultiMarketCost")
        # Accept spelling such as ImBalanceVolume, but store one canonical name.
        modes_by_name = {mode.casefold(): mode for mode in modes}
        if (not isinstance(operating_mode, str)
                or operating_mode.casefold() not in modes_by_name):
            raise ValueError(f"operating_mode must be one of {modes}.")
        self.operating_mode = modes_by_name[operating_mode.casefold()]
        self.terminal_penalty_weight = self._terminal_penalty_weight_for_mode(
            terminal_penalty_weight, modes_by_name
        )
        self.settings = settings if settings is not None else OptimizerSettings()
        grid_limit = self.settings.grid_import_nominal_power
        if grid_limit is None:
            grid_limit = self.settings.aggregator_grid_nominal_power
        battery_power = sum(battery_from_building(b).nominal_power
                            for b in self.meta_env.buildings)
        self.settings = replace(
            self.settings, intraday_market_limit=0, imbalance_market_limit=grid_limit,
            balancing_market_limit=(battery_power
                                    if self.operating_mode == "MultiMarketCost" else 0),
        )
        self.normalize = normalize
        self.soc_init_mode = soc_init_mode
        if self.soc_init_mode not in ("mixed", "fixed", "random"):
            raise ValueError("soc_init_mode must be mixed, fixed or random.")
        self.scheduling_mode = normalize_mode(self.settings.scheduling_mode)
        self.dt = float(self.meta_env.dt)

        if not np.isfinite(self.dt) or self.dt <= 0:
            raise ValueError("MetaLearnEnv.dt must be positive and finite.")

        self.balancing_market_limit = energy_limit(
            self.settings.balancing_market_limit, self.dt
        )
        self.imbalance_market_limit = energy_limit(
            self.settings.imbalance_market_limit, self.dt
        )

        import_power = self.settings.grid_import_nominal_power
        export_power = self.settings.grid_export_nominal_power
        if self.scheduling_mode == "aggregator":
            if import_power is None:
                import_power = self.settings.aggregator_grid_nominal_power
            if export_power is None:
                export_power = self.settings.aggregator_grid_nominal_power

        self.grid_import_limit = energy_limit(import_power, self.dt)
        self.grid_export_limit = energy_limit(export_power, self.dt)

        self.buildings = self.meta_env.buildings
        self._initialize_batteries()

        excluded_fields = set()
        if observation_variant == 2:
            excluded_fields.add("initial_deviation")
        elif observation_variant in (3, 4, 5):
            excluded_fields.update(("day_ahead_net_electricity_consumption",
                                    "net_electricity_consumption_without_storage"))
            if observation_variant == 4:
                excluded_fields.add("battery_energy")
            elif observation_variant == 5:
                excluded_fields.update(("flexibility_up", "flexibility_down"))
        if self.operating_mode != "MultiMarketCost":
            excluded_fields.update((
                "price_dispatch_up", "price_dispatch_down", "regulation_state"
            ))
        if self.operating_mode == "ImbalanceVolume":
            excluded_fields.update(("price_surplus", "price_shortage"))
        self._observation_indices = [
            i for i, name in enumerate(self.OBSERVATIONS)
            if name not in excluded_fields
        ]
        self.observation_names = tuple(
            self.OBSERVATIONS[i] for i in self._observation_indices
        )
        self.local_observation_names = self.observation_names
        if not self.central_agent:
            self.observation_names = tuple(f"{name}/{field}" for name in self.batteries
                                           for field in self.local_observation_names)

        if self.normalize:
            if not self.central_agent and (
                    not isinstance(normalizer, Mapping) or set(normalizer) != set(self.batteries)):
                raise ValueError("Provide one training-fitted normalizer per building.")
            normalizers = [normalizer] if self.central_agent else normalizer.values()
            for item in normalizers:
                if not isinstance(item, ObservationNormalizer) or len(item.low) != len(self.OBSERVATIONS):
                    raise ValueError("Each normalizer must use the full 12-feature order.")
        self.normalizer = normalizer
        self.observation = None
        self.normalized_observation = None

        power_limits = np.array([b.nominal_power * self.dt for b in self.batteries.values()])
        action_limit = (1.0 if self.normalize else
                        float(power_limits.sum()) if self.central_agent else power_limits)
        self.action_space = spaces.Box(
            -action_limit, action_limit,
            shape=(1 if self.central_agent else len(self.batteries),), dtype=np.float32
        )
        self.observation_space = spaces.Box(
            -1.0 if self.normalize else -np.inf,
            1.0 if self.normalize else np.inf,
            shape=(len(self.observation_names),),
            dtype=np.float32,
        )

        self.data = {}
        self.time_step = None
        self.time_steps = None
        self.total_profit = 0.0
        self._done = True

    def _terminal_penalty_weight_for_mode(self, weight, modes_by_name):
        """Return a non-negative terminal-penalty weight for this mode.

        A scalar applies to every operating mode.  A mapping may use any of
        the canonical mode names case-insensitively; omitted modes default to
        one, which preserves the scalar default behavior.
        """
        if isinstance(weight, Mapping):
            weights = {}
            for mode, value in weight.items():
                if not isinstance(mode, str) or mode.casefold() not in modes_by_name:
                    raise ValueError(
                        "terminal_penalty_weight keys must be operating modes."
                    )
                weights[modes_by_name[mode.casefold()]] = value
            weight = weights.get(self.operating_mode, 1.0)

        try:
            weight = float(weight)
        except (TypeError, ValueError) as exc:
            raise TypeError(
                "terminal_penalty_weight must be a number or mode-to-number mapping."
            ) from exc
        if not np.isfinite(weight) or weight < 0.0:
            raise ValueError(
                "terminal_penalty_weight must be finite and non-negative."
            )
        return weight

    def _initialize_batteries(self):
        names = [building.name for building in self.buildings]
        if not names or len(names) != len(set(names)):
            raise ValueError("Buildings must be nonempty with unique names.")
        if self.scheduling_mode == "building" and len(names) != 1:
            raise ValueError("building mode requires exactly one building.")

        self.batteries = {
            building.name: battery_from_building(building)
            for building in self.buildings
        }

    def reset(self, *, seed=None, options=None):
        options = dict(options or {})
        evaluation = options.pop("evaluation", False)
        continue_soc = options.pop("continue_soc", False)
        if continue_soc and (not evaluation or not self._evaluation
                             or not self._done or self.time_step != self.time_steps):
            raise ValueError("SOC continuation requires a completed evaluation episode.")
        previous_end = (self.meta_env.episode_tracker.episode_end_time_step
                        if continue_soc else None)
        super().reset(seed=seed)
        self._done = True
        self.observation = None
        self.normalized_observation = None

        self.meta_env.reset(seed=seed, options=options or None)
        self.buildings = self.meta_env.buildings
        if continue_soc:
            if self.meta_env.episode_tracker.episode_start_time_step != previous_end + 1:
                raise ValueError("SOC continuation requires consecutive days.")
            if {b.name for b in self.buildings} != set(self.batteries):
                raise ValueError("Buildings changed during continuous evaluation.")
            for building in self.buildings:
                battery = self.batteries[building.name]
                configured = battery_from_building(building)
                fields = ("capacity", "nominal_power", "min_soc", "efficiency", "initial_energy")
                if (any(getattr(battery, key) != getattr(configured, key) for key in fields)
                        or not np.isfinite(battery.energy)
                        or not battery.capacity * battery.min_soc <= battery.energy <= battery.capacity):
                    raise ValueError(f"Battery configuration/state changed for {building.name}.")
            # Keep the live adapters and their energy; do not reinitialize them.
        else:
            self._initialize_batteries()
        self._evaluation = evaluation
        if not evaluation:
            use_configured = (self.soc_init_mode == "fixed" or
                              (self.soc_init_mode == "mixed" and self.np_random.random() < 0.5))
            if not use_configured:
                for battery in self.batteries.values():
                    battery.energy = float(self.np_random.uniform(
                        battery.capacity * battery.min_soc, battery.capacity
                    ))

        self.time_step = 0
        available = int(self.meta_env.time_steps)
        self.time_steps = min(
            self.settings.time_steps or available, available
        )
        if self.time_steps <= 0:
            raise ValueError("The selected episode contains no timesteps.")

        self.total_profit = 0.0
        observation = self._get_observation()
        self._done = False

        return observation, self._get_info()

    def _get_info(self):
        start = int(
            self.meta_env.episode_tracker.episode_start_time_step
        )
        return {
            "episode_index": int(self.meta_env.episode),
            "time_step": self.time_step,
            "absolute_time_step": start + self.time_step,
            "time_steps": self.time_steps,
            # At reset: initial state. At step: the state used to choose the action.
            "observation": dict(zip(
                self.observation_names, self.observation.tolist(),
            )),
            "normalized_observation": dict(zip(
                self.observation_names, self.normalized_observation.tolist(),
            )) if self.normalized_observation is not None else None,
        }

    def _battery_bounds(self):
        """Immediate physical bounds; terminal SOC does not restrict actions."""
        return np.asarray(
            [battery.bounds(self.dt) for battery in self.batteries.values()],
            dtype=float,
        )

    def _terminal_penalty(self):
        """Evaluate after the final battery action, before incrementing time_step."""
        if self.time_step != self.time_steps - 1:
            return 0.0, 0.0

        error = float(sum(
            abs(battery.energy - battery.initial_energy)
            for battery in self.batteries.values()
        ))
        penalty = (
            self.settings.terminal_soc_penalty * error
            if not self._evaluation and self.operating_mode != "ImbalanceVolume"
            else 0.0
        )
        return error, float(penalty)

    def _get_observation(self):
        self.data = {
            building.name: get_data(
                building, start=self.time_step, horizon=1
            )
            for building in self.buildings
        }
        items = list(self.data.values())
        reference = items[0]

        # Imbalance prices remain necessary for financial reporting in volume mode.
        fields = ["price_surplus", "price_shortage"]
        if self.operating_mode == "MultiMarketCost":
            fields.extend((
                "balancing_up_price", "balancing_down_price", "regulation_state"
            ))
        for item in items[1:]:
            for field in fields:
                if not np.allclose(
                    getattr(item, field), getattr(reference, field)
                ):
                    raise ValueError(f"Buildings must share {field}.")

        bounds = self._battery_bounds()
        # BuildingData still uses these legacy field names; translate only here.
        self.day_ahead_net_electricity_consumption = float(sum(
            item.day_ahead_net_energy[0] for item in items
        ))
        self.net_electricity_consumption_without_storage = float(sum(
            item.load[0] - item.pv[0] for item in items
        ))
        self.initial_deviation = (self.day_ahead_net_electricity_consumption
                                  - self.net_electricity_consumption_without_storage)
        if not self.central_agent:
            rows = []
            for item, battery, (lower, upper) in zip(items, self.batteries.values(), bounds):
                rows.append(np.asarray([
                    self.time_step, item.day_ahead_net_energy[0], item.load[0] - item.pv[0],
                    battery.energy, item.day_ahead_net_energy[0] - (item.load[0] - item.pv[0]),
                    -lower, upper, item.price_surplus[0], item.price_shortage[0],
                    item.balancing_up_price[0], item.balancing_down_price[0],
                    item.regulation_state[0],
                ], dtype=float))
            self.observation = np.concatenate([row[self._observation_indices] for row in rows])
            self.normalized_observation = (np.concatenate([
                self.normalizer[name].transform(row)[self._observation_indices]
                for name, row in zip(self.batteries, rows)
            ]) if self.normalize else None)
            return (self.normalized_observation.copy() if self.normalize
                    else self.observation.astype(np.float32))
        observation = np.asarray([
            self.time_step,
            self.day_ahead_net_electricity_consumption,
            self.net_electricity_consumption_without_storage,
            sum(b.energy for b in self.batteries.values()),
            self.initial_deviation,
            -bounds[:, 0].sum(),
            bounds[:, 1].sum(),
            reference.price_surplus[0],
            reference.price_shortage[0],
            reference.balancing_up_price[0],
            reference.balancing_down_price[0],
            reference.regulation_state[0],
        ], dtype=float)

        self.observation = observation[self._observation_indices]
        self.normalized_observation = None
        if self.normalize:
            # Transform the full feature order before selecting this mode's fields.
            self.normalized_observation = self.normalizer.transform(observation)[
                self._observation_indices
            ]
            return self.normalized_observation.copy()
        return self.observation.astype(np.float32)

    def _balancing_limits(self):
        if self.operating_mode != "MultiMarketCost":
            return 0.0, 0.0
        reference = next(iter(self.data.values()))
        state = int(reference.regulation_state[0])

        # Same nominal-power cap as the expert's simplified market model.
        capacity = sum(
            b.nominal_power * self.dt for b in self.batteries.values()
        )
        limit = min(self.balancing_market_limit, capacity)

        return (
            limit if state in (1, 2) else 0.0,
            limit if state in (-1, 2) else 0.0,
        )

    def _allocate_market(self, deviation, balancing_up_limit, balancing_down_limit):
        reference = next(iter(self.data.values()))

        if self.operating_mode != "MultiMarketCost":
            # Deviation is scheduled minus actual consumption: positive is surplus.
            imbalance_long = float(max(deviation, 0.0))
            imbalance_short = float(max(-deviation, 0.0))
            # step() projects dispatch onto this limit; allow rounding at the bound.
            if max(imbalance_long, imbalance_short) > self.imbalance_market_limit + 1e-7:
                raise RuntimeError("Market allocation exceeds the imbalance market limit.")
            imbalance_profit = (
                float(reference.price_surplus[0]) * imbalance_long
                - float(reference.price_shortage[0]) * imbalance_short
            )
            return {
                "balancing_up": 0.0,
                "balancing_down": 0.0,
                "imbalance_long": imbalance_long,
                "imbalance_short": imbalance_short,
                "balancing_profit": 0.0,
                "imbalance_profit": float(imbalance_profit),
                "real_time_profit": float(imbalance_profit),
                # The unique feasible allocation is analytically optimal; no solve.
                "optimization_status": int(GRB.OPTIMAL),
            }

        with gp.Model("market_allocation") as model:
            model.Params.OutputFlag = int(self.settings.verbose)
            model.Params.TimeLimit = self.settings.time_limit

            def market_pair(name, positive_limit, negative_limit):
                positive = model.addVar(
                    lb=0.0,
                    ub=min(positive_limit, GRB.INFINITY),
                    name=f"{name}_positive",
                )
                negative = model.addVar(
                    lb=0.0,
                    ub=min(negative_limit, GRB.INFINITY),
                    name=f"{name}_negative",
                )
                return positive, negative

            long_limit = max(deviation, 0.0)
            short_limit = max(-deviation, 0.0)

            # The deviation sign makes one side of each pair zero already;
            # binary variables and indicator constraints are unnecessary.
            balancing_up, balancing_down = market_pair(
                "balancing",
                min(balancing_up_limit, long_limit),
                min(balancing_down_limit, short_limit),
            )
            imbalance_long, imbalance_short = market_pair(
                "imbalance",
                min(self.imbalance_market_limit, long_limit),
                min(self.imbalance_market_limit, short_limit),
            )

            model.addConstr(
                deviation == (
                    imbalance_long - imbalance_short + balancing_up - balancing_down
                ),
                name="market_energy_balance",
            )

            balancing_profit = (
                float(reference.balancing_up_price[0]) * balancing_up
                - float(reference.balancing_down_price[0]) * balancing_down
            )
            imbalance_profit = (
                float(reference.price_surplus[0]) * imbalance_long
                - float(reference.price_shortage[0]) * imbalance_short
            )
            model.setObjective(
                balancing_profit + imbalance_profit, GRB.MAXIMIZE
            )
            model.optimize()

            if model.Status != GRB.OPTIMAL:
                raise RuntimeError(
                    f"Market allocation failed: status={model.Status}."
                )

            return {
                "balancing_up": float(balancing_up.X),
                "balancing_down": float(balancing_down.X),
                "imbalance_long": float(imbalance_long.X),
                "imbalance_short": float(imbalance_short.X),
                "balancing_profit": float(balancing_profit.getValue()),
                "imbalance_profit": float(imbalance_profit.getValue()),
                "real_time_profit": float(
                    (balancing_profit + imbalance_profit).getValue()
                ),
                "optimization_status": int(model.Status),
            }

    def _pv_curtailment(self, net, available_pv, up_limit, down_limit):
        """Optimize bounded PV after battery dispatch, using settlement breakpoints.

        Net consumption increases by curtailment. The objective is piecewise
        linear, so its optimum is at a bound or market-allocation breakpoint.
        Portfolio curtailment is realizable per building in proportion to PV.
        Ties retain the most PV. All quantities here are kWh per timestep.
        """
        da = self.day_ahead_net_electricity_consumption
        limit = self.imbalance_market_limit
        lower = max(net, -self.grid_export_limit, da - limit - up_limit)
        upper = min(net + available_pv, self.grid_import_limit, da + limit + down_limit)
        if lower > upper + 1e-7:
            raise RuntimeError("No PV dispatch satisfies grid and market limits.")
        candidates = np.unique(np.clip(
            [lower, upper, da, da - up_limit, da + down_limit, da - limit, da + limit],
            lower, max(lower, upper),
        ))
        deviation = da - candidates
        if self.operating_mode == "ImbalanceVolume":
            scores = -np.abs(deviation)
        else:
            reference = next(iter(self.data.values()))
            positive = deviation >= 0
            volume = np.abs(deviation)
            imbalance_price = np.where(positive, reference.price_surplus[0],
                                       -reference.price_shortage[0])
            if self.operating_mode == "ImbalanceCost":
                scores = imbalance_price * volume
                return float(np.clip(candidates[np.argmax(scores)] - net, 0, available_pv))
            balancing_price = np.where(positive, reference.balancing_up_price[0],
                                       -reference.balancing_down_price[0])
            balancing = np.where(
                balancing_price > imbalance_price,
                np.minimum(volume, np.where(positive, up_limit, down_limit)),
                np.maximum(volume - limit, 0),
            )
            scores = imbalance_price * (volume - balancing) + balancing_price * balancing
        return float(np.clip(candidates[np.argmax(scores)] - net, 0, available_pv))

    def step(self, action):
        if self._done:
            raise RuntimeError("Call reset() before stepping.")

        action = np.asarray(action, dtype=float)
        if (
            action.shape != self.action_space.shape
            or not np.isfinite(action).all()
            or np.any(action < self.action_space.low)
            or np.any(action > self.action_space.high)
        ):
            raise ValueError(f"Action must have shape {self.action_space.shape} and lie within action_space.")

        action_value = float(action[0])
        bounds = self._battery_bounds()
        flexibility_up = -bounds[:, 0].sum()
        flexibility_down = bounds[:, 1].sum()
        initial_deviation = self.initial_deviation
        charge_scale, discharge_scale = flexibility_down, flexibility_up
        if self.normalize and self.operating_mode == "ImbalanceVolume":
            # Most deviations are much smaller than battery power. Full-power
            # scaling makes almost every exploratory charge overshoot the target,
            # while a discharge at minimum SOC is harmless and becomes a trap.
            correction = abs(initial_deviation)
            charge_scale = min(charge_scale, correction)
            discharge_scale = min(discharge_scale, correction)
        requested_flexibility = (
            action_value * (charge_scale if action_value >= 0 else discharge_scale)
            if self.normalize else action_value
        )
        if not self.central_agent:
            if self.normalize:
                scales = np.where(action >= 0, bounds[:, 1], -bounds[:, 0])
                if self.operating_mode == "ImbalanceVolume":
                    local_correction = np.asarray([
                        abs(item.day_ahead_net_energy[0] - (item.load[0] - item.pv[0]))
                        for item in self.data.values()
                    ])
                    scales = np.minimum(scales, local_correction)
                requested_dispatch = action * scales
            else:
                requested_dispatch = action
            requested_flexibility = float(requested_dispatch.sum())
            dispatch = np.clip(requested_dispatch, bounds[:, 0], bounds[:, 1])
            # CSV action remains numeric: equivalent portfolio fraction (or kWh).
            limit = flexibility_down if requested_flexibility >= 0 else flexibility_up
            action_value = (requested_flexibility / limit if limit > 0 else 0.0
                            ) if self.normalize else requested_flexibility

        balancing_up_limit, balancing_down_limit = self._balancing_limits()
        available_pv = float(sum(item.pv[0] for item in self.data.values()))

        lower = max(
            bounds[:, 0].sum(),
            -self.grid_export_limit - self.net_electricity_consumption_without_storage - available_pv,
            initial_deviation - self.imbalance_market_limit - balancing_up_limit - available_pv,
        )
        upper = min(
            bounds[:, 1].sum(),
            self.grid_import_limit - self.net_electricity_consumption_without_storage,
            initial_deviation + self.imbalance_market_limit + balancing_down_limit,
        )

        if lower > upper + 1e-7:
            raise RuntimeError(
                "No dispatch satisfies battery, grid and market limits."
            )

        aggregate_flexibility = float(np.clip(
            requested_flexibility if self.central_agent else dispatch.sum(), lower, max(lower, upper)
        ))

        # Allocate only in the requested feasible direction. In particular,
        # zero aggregate dispatch must leave every battery idle.
        if self.central_agent:
            limits = bounds[:, 1] if aggregate_flexibility >= 0 else -bounds[:, 0]
            dispatch = (aggregate_flexibility * limits / limits.sum()
                        if limits.sum() > 0 else np.zeros(len(limits)))
        else:
            # Keep local decisions intact unless their sum violates portfolio constraints.
            correction = aggregate_flexibility - dispatch.sum()
            headroom = bounds[:, 1] - dispatch if correction >= 0 else dispatch - bounds[:, 0]
            if headroom.sum() > 0:
                dispatch += correction * headroom / headroom.sum()
        aggregate_flexibility = float(dispatch.sum())
        net_electricity_consumption = (
            self.net_electricity_consumption_without_storage + aggregate_flexibility
        )
        pv_curtailment = self._pv_curtailment(
            net_electricity_consumption, available_pv, balancing_up_limit, balancing_down_limit
        )
        net_electricity_consumption += pv_curtailment
        deviation = (
            self.day_ahead_net_electricity_consumption - net_electricity_consumption
        )

        # Market failures must not mutate battery state.
        market = self._allocate_market(
            deviation, balancing_up_limit, balancing_down_limit
        )
        device_info = {
            name: battery.apply(float(value), self.dt)
            for (name, battery), value in zip(
                self.batteries.items(), dispatch
            )
        }
        for i, (name, device) in enumerate(device_info.items()):
            pv = float(self.data[name].pv[0])
            curtailed = pv_curtailment * pv / available_pv if available_pv > 0 else 0.0
            device.update(solar_generation=pv - curtailed, pv_curtailment=curtailed)
            if not self.central_agent:
                device.update(action=float(action[i]), requested_flexibility=float(requested_dispatch[i]),
                              action_projection=float(dispatch[i] - requested_dispatch[i]))
        terminal_error, terminal_penalty = self._terminal_penalty()

        profit = market["real_time_profit"]
        reward = (
            -(abs(market["imbalance_long"]) + abs(market["imbalance_short"]))
            if self.operating_mode == "ImbalanceVolume"
            else profit
        ) - self.terminal_penalty_weight * terminal_penalty
        self.total_profit += profit
        info = {
            **self._get_info(),
            **market,
            "action": action_value,
            "requested_flexibility": float(requested_flexibility),
            "aggregate_flexibility": aggregate_flexibility,
            "action_projection": aggregate_flexibility - float(requested_flexibility),
            "day_ahead_net_electricity_consumption": (
                self.day_ahead_net_electricity_consumption
            ),
            "net_electricity_consumption_without_storage": (
                self.net_electricity_consumption_without_storage + pv_curtailment
            ),
            "solar_generation": available_pv - pv_curtailment,
            "pv_curtailment": pv_curtailment,
            "net_electricity_consumption": net_electricity_consumption,
            "deviation": deviation,
            "grid_import": max(net_electricity_consumption, 0.0),
            "grid_export": max(-net_electricity_consumption, 0.0),
            "devices": device_info,
            "total_profit": self.total_profit,
            "terminal_energy_error": terminal_error,
            "terminal_soc_penalty": terminal_penalty,
            "terminal_penalty_weight": self.terminal_penalty_weight,
            "weighted_terminal_soc_penalty": (
                self.terminal_penalty_weight * terminal_penalty
            ),
            "reward": float(reward),
        }

        self.time_step += 1
        terminated = self.time_step >= self.time_steps
        self._done = terminated

        if terminated:
            # No next data row exists. Return a terminal placeholder, not a
            # normalized physical state; info retains the final decision state.
            self.observation = None
            self.normalized_observation = None
            observation = np.zeros(len(self.observation_names), dtype=np.float32)
        else:
            observation = self._get_observation()
        return observation, float(reward), bool(terminated), False, info

    def close(self):
        pass  # Each Gurobi model is disposed by its context manager.
