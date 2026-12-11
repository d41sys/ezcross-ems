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

import math
import numbers
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from ezcross_engine.data import ForecastBundle
from ezcross_engine.district import District, _profile_at

# Discrete action set: BESS power as a fraction of the building's max power.
# Negative = discharge, positive = charge, 0.0 = idle.
ACTION_SET: tuple[float, ...] = (-1.0, -0.5, 0.0, 0.5, 1.0)
_IDLE_ACTION_INDEX: Final[int] = ACTION_SET.index(0.0)

# Reward shaping weights (penalties are subtracted from grid cost reward).
_UNMET_PENALTY: Final[float] = 10.0
_TRANSFORMER_PENALTY: Final[float] = 5.0


def _require_finite_float(
    value: object,
    *,
    name: str,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(
            f"{name} must be a real number (not bool), got {type(value).__name__}"
        )
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if strictly_positive and out <= 0.0:
        raise ValueError(f"{name} must be > 0, got {out!r}")
    if min_value is not None and out < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {out!r}")
    return out


def _require_finite_series(
    values: Sequence[float],
    *,
    name: str,
    min_value: float | None = None,
) -> None:
    for idx, val in enumerate(values):
        _require_finite_float(val, name=f"{name}[{idx}]", min_value=min_value)


def _require_action_index(value: object, *, agent_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise TypeError(
            f"action index for agent {agent_name!r} must be an int (not bool), "
            f"got {type(value).__name__}"
        )
    idx = int(value)
    if idx < 0 or idx >= len(ACTION_SET):
        raise ValueError(
            f"action index for agent {agent_name!r} out of range "
            f"[0, {len(ACTION_SET) - 1}]: {idx}"
        )
    return idx


def _extract_soc_state(info: Mapping[str, object]) -> dict[str, float]:
    raw_soc = info.get("soc_state")
    if not isinstance(raw_soc, Mapping):
        raise TypeError(
            "District step info['soc_state'] must be a mapping, "
            f"got {type(raw_soc).__name__}"
        )
    soc: dict[str, float] = {}
    for key, val in raw_soc.items():
        if not isinstance(key, str):
            raise TypeError(f"soc_state keys must be str, got {type(key).__name__}")
        soc[key] = _require_finite_float(val, name=f"soc_state[{key!r}]", min_value=0.0)
    return soc


@dataclass(frozen=True, slots=True)
class AgentSpec:
    """Static description of one agent (building) in the environment."""

    name: str
    has_battery: bool
    max_power_kw: float

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("AgentSpec.name must be a non-empty string")
        if not isinstance(self.has_battery, bool):
            raise TypeError(
                f"AgentSpec.has_battery must be a bool, "
                f"got {type(self.has_battery).__name__}"
            )
        _require_finite_float(
            self.max_power_kw, name="AgentSpec.max_power_kw", min_value=0.0
        )


@dataclass(frozen=True, slots=True)
class StepOutput:
    """Result of :meth:`EzcrossMultiAgentEnv.step` (immutable)."""

    observations: dict[str, tuple[float, ...]]
    reward: float
    terminated: bool
    info: dict[str, object]

    def __post_init__(self) -> None:
        _require_finite_float(self.reward, name="StepOutput.reward")
        if not isinstance(self.terminated, bool):
            raise TypeError(
                f"StepOutput.terminated must be a bool, "
                f"got {type(self.terminated).__name__}"
            )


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
        if not isinstance(district, District):
            raise TypeError(
                f"district must be a District, got {type(district).__name__}"
            )
        if forecast is not None and not isinstance(forecast, ForecastBundle):
            raise TypeError(
                f"forecast must be a ForecastBundle or None, "
                f"got {type(forecast).__name__}"
            )
        if (
            isinstance(district.horizon_hours, bool)
            or not isinstance(district.horizon_hours, int)
            or district.horizon_hours <= 0
        ):
            raise ValueError(
                f"district.horizon_hours must be a positive int, "
                f"got {district.horizon_hours!r}"
            )
        if (
            isinstance(district.timestep_minutes, bool)
            or not isinstance(district.timestep_minutes, int)
            or district.timestep_minutes <= 0
        ):
            raise ValueError(
                f"district.timestep_minutes must be a positive int, "
                f"got {district.timestep_minutes!r}"
            )
        _require_finite_float(
            district.grid_limit_kw,
            name="district.grid_limit_kw",
            strictly_positive=True,
        )
        if district.transformer_limit_kw is not None:
            _require_finite_float(
                district.transformer_limit_kw,
                name="district.transformer_limit_kw",
                strictly_positive=True,
            )

        building_index: dict[str, int] = {}
        agents: list[AgentSpec] = []
        for idx, b in enumerate(district.buildings):
            if not b.name.strip():
                raise ValueError(f"district.buildings[{idx}].name must be non-empty")
            if b.name in building_index:
                raise ValueError(
                    f"District contains duplicate building name {b.name!r}"
                )
            building_index[b.name] = idx
            _require_finite_series(
                b.energy_profile.values,
                name=f"building[{b.name!r}].energy_profile.values",
            )
            if b.pv_generation is not None:
                _require_finite_series(
                    b.pv_generation.values,
                    name=f"building[{b.name!r}].pv_generation.values",
                )
            if b.battery is not None:
                _require_finite_float(
                    b.battery.capacity_kwh,
                    name=f"building[{b.name!r}].battery.capacity_kwh",
                    strictly_positive=True,
                )
                max_power_kw = _require_finite_float(
                    b.battery.peak_power_kw,
                    name=f"building[{b.name!r}].battery.peak_power_kw",
                    min_value=0.0,
                )
            else:
                max_power_kw = 0.0
            agents.append(
                AgentSpec(
                    name=b.name,
                    has_battery=b.battery is not None,
                    max_power_kw=max_power_kw,
                )
            )

        if forecast is not None:
            if forecast.price is not None:
                _require_finite_series(
                    forecast.price.values, name="forecast.price.values"
                )
            if forecast.pricing_export is not None:
                _require_finite_series(
                    forecast.pricing_export.values,
                    name="forecast.pricing_export.values",
                )

        self._district = district
        self._forecast = forecast
        self._building_index = building_index
        self._agents: tuple[AgentSpec, ...] = tuple(agents)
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
        raw_soc = self._district.reset()
        self._soc = {
            name: _require_finite_float(
                val, name=f"initial_soc[{name!r}]", min_value=0.0
            )
            for name, val in raw_soc.items()
        }
        self._done = False
        return self.observe()

    def step(self, action_indices: Mapping[str, int]) -> StepOutput:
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
        if not isinstance(action_indices, Mapping):
            raise TypeError(
                f"action_indices must be a mapping, got {type(action_indices).__name__}"
            )

        setpoints = self._actions_to_setpoints(action_indices)
        result = self._district.step(
            setpoints,
            hour=self._hour,
            soc_state=self._soc,
            forecast=self._forecast,
        )

        # Validate every output before mutating episode state so a failure
        # never leaves _soc, _done, and _hour partially advanced.
        new_soc = _extract_soc_state(result.info)
        if not isinstance(result.terminated, bool):
            raise ValueError(
                f"result.terminated must be a bool, got {result.terminated!r}"
            )
        base_reward = _require_finite_float(result.reward, name="result.reward")
        unmet_kw = _require_finite_float(
            result.info.get("unmet_kw"), name="result.info['unmet_kw']", min_value=0.0
        )
        transformer_excess_kw = _require_finite_float(
            result.info.get("transformer_excess_kw"),
            name="result.info['transformer_excess_kw']",
            min_value=0.0,
        )
        shaped_reward = _require_finite_float(
            base_reward
            - _UNMET_PENALTY * unmet_kw
            - _TRANSFORMER_PENALTY * transformer_excess_kw,
            name="shaped_reward",
        )

        self._soc = new_soc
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
        hour_norm = self._hour_norm()
        headroom_norm = self._transformer_headroom_norm()
        return {
            agent.name: self._agent_obs(agent, hour_norm, headroom_norm)
            for agent in self._agents
        }

    @property
    def global_state(self) -> tuple[float, ...]:
        """Centralized global-state vector for a critic / mixing network."""
        hour_norm = self._hour_norm()
        flat: list[float] = []
        district_net_kw = 0.0
        for building in self._district.buildings:
            demand_kw = _require_finite_float(
                _profile_at(building.energy_profile.values, self._hour),
                name=f"demand_kw[{building.name!r}]",
            )
            pv_kw = (
                _require_finite_float(
                    _profile_at(building.pv_generation.values, self._hour),
                    name=f"pv_kw[{building.name!r}]",
                )
                if building.pv_generation is not None
                else 0.0
            )
            flat.extend((demand_kw, pv_kw, self._soc_fraction(building.name)))
            district_net_kw += demand_kw - pv_kw
        flat.append(hour_norm)
        flat.append(_require_finite_float(district_net_kw, name="district_net_kw"))
        return tuple(flat)

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _hour_norm(self) -> float:
        raw = self._hour / max(1, self.horizon_hours - 1)
        return min(1.0, max(0.0, raw))

    def _agent_obs(
        self, agent: AgentSpec, hour_norm: float, headroom_norm: float
    ) -> tuple[float, ...]:
        building = self._district.buildings[self._index(agent.name)]
        demand_kw = _require_finite_float(
            _profile_at(building.energy_profile.values, self._hour),
            name=f"demand_kw[{agent.name!r}]",
        )
        pv_kw = (
            _require_finite_float(
                _profile_at(building.pv_generation.values, self._hour),
                name=f"pv_kw[{agent.name!r}]",
            )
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

    def _actions_to_setpoints(
        self, action_indices: Mapping[str, int]
    ) -> dict[str, float]:
        unknown = [
            key
            for key in action_indices
            if not isinstance(key, str) or key not in self._building_index
        ]
        if unknown:
            raise ValueError(f"Unknown agent name(s) in action_indices: {unknown!r}")

        setpoints: dict[str, float] = {}
        for agent in self._agents:
            if agent.name in action_indices:
                idx = _require_action_index(
                    action_indices[agent.name], agent_name=agent.name
                )
            else:
                idx = _IDLE_ACTION_INDEX
            if not agent.has_battery:
                continue
            setpoints[agent.name] = ACTION_SET[idx] * agent.max_power_kw
        return setpoints

    def _soc_fraction(self, name: str) -> float:
        building = self._district.buildings[self._index(name)]
        if building.battery is None or building.battery.capacity_kwh <= 0.0:
            return 0.0
        return _require_finite_float(
            self._soc.get(name, 0.0) / building.battery.capacity_kwh,
            name=f"soc_fraction[{name!r}]",
        )

    def _transformer_headroom_norm(self) -> float:
        """Fraction of transformer capacity still free (1.0 if unconstrained)."""
        limit = self._district.transformer_limit_kw
        if limit is None or limit <= 0.0:
            return 1.0
        peak = _require_finite_float(
            self._district.peak_net_load_kw, name="district.peak_net_load_kw"
        )
        if peak <= 0.0:
            return 1.0
        return max(0.0, min(1.0, (limit - peak) / limit))

    def _index(self, name: str) -> int:
        idx = self._building_index.get(name)
        if idx is None:
            raise KeyError(f"Unknown building '{name}'")
        return idx
