"""EzcrossMultiAgentEnv — stateful multi-agent RL environment over a District.

This is the foundation for multi-agent RL algorithms (e.g. QMIX): the immutable
:class:`~ezcross_engine.district.District` provides *pure* step physics, while
this environment owns the per-episode mutable state (current hour + SoC) and
exposes a CityLearn/PettingZoo-style observation/action API.

Design
------
* One agent per building (whether or not it has a battery — battery-less agents
  simply have a no-op action).
* **Centralized-training / decentralized-execution** ready: per-agent local
  observations come from :meth:`observe`, while :attr:`global_state` exposes the
  full vector a centralized critic / mixing network needs.
* Discrete actions map to BESS power fractions via :data:`ACTION_SET`. Continuous
  control can be added later without changing the env contract.

The environment is intentionally framework-agnostic (no torch/gymnasium import)
so it can be unit-tested standalone and reused by any RL backend.
"""

from __future__ import annotations

from dataclasses import dataclass

from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District, _prices_at, _profile_at

# Discrete action set: BESS power as a fraction of the building's max power.
# Negative = discharge, positive = charge, 0.0 = idle.
ACTION_SET: tuple[float, ...] = (-1.0, -0.5, 0.0, 0.5, 1.0)

# Reward shaping weights (penalties are subtracted from grid cost reward).
_UNMET_PENALTY = 10.0
_TRANSFORMER_PENALTY = 5.0


@dataclass(frozen=True, slots=True)
class AgentSpec:
    """Static description of one agent (building) in the environment."""

    name: str
    has_battery: bool
    max_power_kw: float


@dataclass(frozen=True, slots=True)
class StepOutput:
    """Result of :meth:`EzcrossMultiAgentEnv.step` (immutable)."""

    observations: dict[str, tuple[float, ...]]
    reward: float
    terminated: bool
    info: dict[str, object]


class EzcrossMultiAgentEnv:
    """Stateful multi-agent wrapper around an immutable District.

    Parameters
    ----------
    district:
        The LEC to simulate. Provides pure step physics and limits.
    forecast:
        Forecast bundle supplying prices for the reward signal. Optional;
        default tariffs are used when absent.

    Notes
    -----
    The env mutates only two pieces of state: :attr:`_hour` and :attr:`_soc`.
    Call :meth:`reset` before the first :meth:`step` and at the start of every
    episode. ``step`` raises :class:`RuntimeError` if called after termination.
    """

    def __init__(
        self,
        district: District,
        forecast: ForecastBundle | None = None,
    ) -> None:
        self._district = district
        self._forecast = forecast
        self._agents: tuple[AgentSpec, ...] = tuple(
            AgentSpec(
                name=b.name,
                has_battery=b.battery is not None,
                max_power_kw=(b.battery.peak_power_kw if b.battery is not None else 0.0),
            )
            for b in district.buildings
        )
        self._hour: int = 0
        self._soc: dict[str, float] = {}
        self._done: bool = True

    # ── Static descriptors ────────────────────────────────────────────────────

    @property
    def agents(self) -> tuple[AgentSpec, ...]:
        """Immutable tuple of agent specs (one per building)."""
        return self._agents

    @property
    def n_agents(self) -> int:
        return len(self._agents)

    @property
    def n_actions(self) -> int:
        """Number of discrete actions available to each agent."""
        return len(ACTION_SET)

    @property
    def horizon_hours(self) -> int:
        return self._district.horizon_hours

    @property
    def obs_size(self) -> int:
        """Length of a single agent's local observation vector."""
        # [hour_norm, demand_kw, pv_kw, soc_frac, transformer_headroom_norm]
        return 5

    @property
    def global_state_size(self) -> int:
        """Length of the centralized global-state vector."""
        # per-agent [demand, pv, soc_frac] + [hour_norm, district_net_kw]
        return self.n_agents * 3 + 2

    # ── Episode control ────────────────────────────────────────────────────────

    def reset(self) -> dict[str, tuple[float, ...]]:
        """Start a new episode and return initial per-agent observations."""
        self._hour = 0
        self._soc = self._district.reset()
        self._done = False
        return self.observe()

    def step(self, action_indices: dict[str, int]) -> StepOutput:
        """Apply one joint action and advance the clock by one hour.

        Parameters
        ----------
        action_indices:
            Mapping ``agent_name → index into ACTION_SET``. Missing agents idle.

        Returns
        -------
        StepOutput
            Next observations, shaped scalar reward, termination flag, and the
            raw District info dict.
        """
        if self._done:
            raise RuntimeError("step() called on a terminated env; call reset() first")

        setpoints = self._actions_to_setpoints(action_indices)
        result = self._district.step(
            setpoints,
            hour=self._hour,
            soc_state=self._soc,
            forecast=self._forecast,
        )

        # Adopt the new SoC returned by the pure physics step.
        self._soc = dict(result.info["soc_state"])  # type: ignore[arg-type]

        unmet_kw = float(result.info["unmet_kw"])  # type: ignore[arg-type]
        transformer_excess_kw = float(result.info["transformer_excess_kw"])  # type: ignore[arg-type]
        shaped_reward = (
            result.reward
            - _UNMET_PENALTY * unmet_kw
            - _TRANSFORMER_PENALTY * transformer_excess_kw
        )

        self._done = result.terminated
        self._hour += 1
        observations = {} if self._done else self.observe()
        return StepOutput(
            observations=observations,
            reward=shaped_reward,
            terminated=result.terminated,
            info=dict(result.info),
        )

    # ── Observations ───────────────────────────────────────────────────────────

    def observe(self) -> dict[str, tuple[float, ...]]:
        """Per-agent local observation at the current hour."""
        hour_norm = self._hour / max(1, self.horizon_hours - 1)
        headroom_norm = self._transformer_headroom_norm()
        return {
            agent.name: self._agent_obs(agent, hour_norm, headroom_norm)
            for agent in self._agents
        }

    @property
    def global_state(self) -> tuple[float, ...]:
        """Centralized global-state vector for a critic / mixing network."""
        hour_norm = self._hour / max(1, self.horizon_hours - 1)
        flat: list[float] = []
        district_net_kw = 0.0
        for building in self._district.buildings:
            demand_kw = _profile_at(building.energy_profile.values, self._hour)
            pv_kw = (
                _profile_at(building.pv_generation.values, self._hour)
                if building.pv_generation is not None
                else 0.0
            )
            flat.extend((demand_kw, pv_kw, self._soc_fraction(building.name)))
            district_net_kw += demand_kw - pv_kw
        flat.append(hour_norm)
        flat.append(district_net_kw)
        return tuple(flat)

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _agent_obs(
        self, agent: AgentSpec, hour_norm: float, headroom_norm: float
    ) -> tuple[float, ...]:
        building = self._district.buildings[self._index(agent.name)]
        demand_kw = _profile_at(building.energy_profile.values, self._hour)
        pv_kw = (
            _profile_at(building.pv_generation.values, self._hour)
            if building.pv_generation is not None
            else 0.0
        )
        return (
            hour_norm,
            demand_kw,
            pv_kw,
            self._soc_fraction(agent.name),
            headroom_norm,
        )

    def _actions_to_setpoints(self, action_indices: dict[str, int]) -> dict[str, float]:
        setpoints: dict[str, float] = {}
        for agent in self._agents:
            if not agent.has_battery:
                continue
            idx = int(action_indices.get(agent.name, ACTION_SET.index(0.0)))
            idx = min(max(0, idx), len(ACTION_SET) - 1)
            setpoints[agent.name] = ACTION_SET[idx] * agent.max_power_kw
        return setpoints

    def _soc_fraction(self, name: str) -> float:
        building = self._district.buildings[self._index(name)]
        if building.battery is None or building.battery.capacity_kwh <= 0.0:
            return 0.0
        return self._soc.get(name, 0.0) / building.battery.capacity_kwh

    def _transformer_headroom_norm(self) -> float:
        """Fraction of transformer capacity still free (1.0 if unconstrained)."""
        limit = self._district.transformer_limit_kw
        if limit is None or limit <= 0.0:
            return 1.0
        peak = self._district.peak_net_load_kw
        if peak <= 0.0:
            return 1.0
        return max(0.0, min(1.0, (limit - peak) / limit))

    def _index(self, name: str) -> int:
        for i, building in enumerate(self._district.buildings):
            if building.name == name:
                return i
        raise KeyError(f"Unknown building '{name}'")
