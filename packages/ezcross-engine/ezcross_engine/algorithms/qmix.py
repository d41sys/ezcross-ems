"""QMIX — multi-agent RL for LEC battery coordination (Phase 3B).

Implements QMIX (Rashid et al., 2018): parameter-shared per-agent Q-networks
combined by a **monotonic mixing network** whose weights are produced by
hypernetworks conditioned on the global state. Monotonicity (∂Q_tot/∂Q_a ≥ 0,
enforced via non-negative mixing weights) guarantees that the argmax of the
joint action equals the per-agent argmax — enabling decentralized execution
while training on a centralized joint value.

Training strategy: **train-per-solve**. Each ``solve()`` trains a fresh policy
for a configurable episode budget on the scenario's own forecast, then runs a
greedy rollout to produce the dispatch Solution. This is self-contained (no
model registry / offline training infra). Episode budget and hyperparameters
are tunable via ``Scenario.overrides`` (keys prefixed ``qmix_``).

Falls back to ``district_milp`` (then ``rule_based``) with ``status="fallback"``
when PyTorch is unavailable or training raises — the engine never crashes.

Environment: :class:`ezcross_engine.env.EzcrossMultiAgentEnv`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import xarray as xr

from ezcross_engine.algorithms.base import OptimizationAlgorithm
from ezcross_engine.env import ACTION_SET, EzcrossMultiAgentEnv
from ezcross_engine.results import (
    AlgorithmMetadata,
    OptimisationStatus,
    Solution,
)
from ezcross_engine.scenario import Scenario

if TYPE_CHECKING:
    from ezcross_engine.data import EnergyProfile, ForecastBundle
    from ezcross_engine.district import District

# Default hyperparameters (overridable via Scenario.overrides["qmix_*"]).
_DEFAULTS: dict[str, float] = {
    "qmix_episodes": 40.0,
    "qmix_seed": 42.0,
    "qmix_hidden": 64.0,
    "qmix_mixer_hidden": 32.0,
    "qmix_lr": 5e-4,
    "qmix_gamma": 0.99,
    "qmix_epsilon_start": 1.0,
    "qmix_epsilon_end": 0.05,
    "qmix_buffer_size": 5000.0,
    "qmix_batch_size": 32.0,
    "qmix_target_update_every": 10.0,
}

try:
    import torch
    import torch.nn as nn

    _TORCH_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without torch
    _TORCH_AVAILABLE = False


@dataclass(frozen=True, slots=True)
class _Config:
    episodes: int
    seed: int
    hidden: int
    mixer_hidden: int
    lr: float
    gamma: float
    epsilon_start: float
    epsilon_end: float
    buffer_size: int
    batch_size: int
    target_update_every: int


def _config(scenario: Scenario) -> _Config:
    def get(key: str) -> float:
        return float(scenario.overrides.get(key, _DEFAULTS[key]))

    return _Config(
        episodes=max(1, int(get("qmix_episodes"))),
        seed=int(get("qmix_seed")),
        hidden=max(8, int(get("qmix_hidden"))),
        mixer_hidden=max(8, int(get("qmix_mixer_hidden"))),
        lr=get("qmix_lr"),
        gamma=min(0.999, max(0.0, get("qmix_gamma"))),
        epsilon_start=get("qmix_epsilon_start"),
        epsilon_end=get("qmix_epsilon_end"),
        buffer_size=max(64, int(get("qmix_buffer_size"))),
        batch_size=max(8, int(get("qmix_batch_size"))),
        target_update_every=max(1, int(get("qmix_target_update_every"))),
    )


def _coerce_scenario(
    district_or_scenario: District | Scenario,
    forecast: ForecastBundle | None,
) -> Scenario:
    if isinstance(district_or_scenario, Scenario):
        return district_or_scenario
    if forecast is None:
        raise TypeError("forecast is required when solve() is called with a District")
    return Scenario(
        name=district_or_scenario.name,
        district=district_or_scenario,
        forecasts=forecast,
        horizon_hours=forecast.horizon_hours,
        runtime_cadence_minutes=forecast.demand.cadence_minutes,
    )


def _window_district(scenario: Scenario, cadence_minutes: int) -> District:
    """District restricted to the scenario window.

    The env terminates after ``district.horizon_hours`` steps and steps the
    battery physics at ``district.timestep_minutes``; both must match the
    sliced forecast the solution is assembled against.
    """
    start = scenario.start_offset_hours
    stop = start + scenario.horizon_hours

    def window(profile: EnergyProfile | None) -> EnergyProfile | None:
        if profile is None:
            return None
        return profile.model_copy(update={"values": profile.values[start:stop]})

    buildings = tuple(
        b.model_copy(
            update={
                "energy_profile": window(b.energy_profile),
                "pv_generation": window(b.pv_generation),
            }
        )
        for b in scenario.district.buildings
    )
    return scenario.district.model_copy(
        update={
            "buildings": buildings,
            "horizon_hours": scenario.horizon_hours,
            "timestep_minutes": cadence_minutes,
        }
    )


# ── Networks (only defined when torch is present) ────────────────────────────

if _TORCH_AVAILABLE:

    class _AgentQNet(nn.Module):
        """Parameter-shared per-agent Q-network: obs → Q-value per action."""

        def __init__(self, obs_size: int, n_actions: int, hidden: int) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(obs_size, hidden),
                nn.ReLU(),
                nn.Linear(hidden, hidden),
                nn.ReLU(),
                nn.Linear(hidden, n_actions),
            )

        def forward(self, obs: torch.Tensor) -> torch.Tensor:
            q: torch.Tensor = self.net(obs)
            return q

    class _MixingNet(nn.Module):
        """Monotonic mixing network with hypernetworks (QMIX core).

        Mixing weights are produced by hypernetworks conditioned on the global
        state and forced non-negative (``abs``) so the joint Q is monotonic in
        each agent's Q — the property that makes decentralized argmax optimal.
        """

        def __init__(self, n_agents: int, state_size: int, mixer_hidden: int) -> None:
            super().__init__()
            self.n_agents = n_agents
            self.mixer_hidden = mixer_hidden
            # Hypernet for first-layer weights (state → n_agents*hidden) and bias.
            self.hyper_w1 = nn.Linear(state_size, n_agents * mixer_hidden)
            self.hyper_b1 = nn.Linear(state_size, mixer_hidden)
            # Hypernet for second-layer weights (state → hidden) and bias (scalar).
            self.hyper_w2 = nn.Linear(state_size, mixer_hidden)
            self.hyper_b2 = nn.Sequential(
                nn.Linear(state_size, mixer_hidden),
                nn.ReLU(),
                nn.Linear(mixer_hidden, 1),
            )

        def forward(self, agent_qs: torch.Tensor, state: torch.Tensor) -> torch.Tensor:
            # agent_qs: (batch, n_agents); state: (batch, state_size)
            batch = agent_qs.size(0)
            w1 = torch.abs(self.hyper_w1(state)).view(
                batch, self.n_agents, self.mixer_hidden
            )
            b1 = self.hyper_b1(state).view(batch, 1, self.mixer_hidden)
            hidden = torch.relu(
                torch.bmm(agent_qs.view(batch, 1, self.n_agents), w1) + b1
            )
            w2 = torch.abs(self.hyper_w2(state)).view(batch, self.mixer_hidden, 1)
            b2 = self.hyper_b2(state).view(batch, 1, 1)
            q_tot: torch.Tensor = torch.bmm(hidden, w2) + b2
            return q_tot.view(batch, 1)


class QMIX(OptimizationAlgorithm):
    """QMIX multi-agent RL dispatcher for LEC battery coordination.

    Trains per ``solve()`` call (configurable episode budget) on the scenario's
    forecast, then greedily rolls out the learned joint policy to produce the
    district dispatch. Decentralized-execution-capable thanks to the monotonic
    mixer. Falls back to ``district_milp`` when torch is unavailable.
    """

    @property
    def name(self) -> str:
        return "qmix"

    def solve(
        self,
        district: District | Scenario,
        forecast: ForecastBundle | None = None,
    ) -> Solution:
        scenario = _coerce_scenario(district, forecast)
        if not _TORCH_AVAILABLE:
            return self._fallback(scenario, reason="pytorch unavailable")
        try:
            # Fork so seeding the solver never changes the caller's RNG stream.
            with torch.random.fork_rng(devices=[]):
                return self._solve_with_torch(scenario)
        except Exception as exc:  # noqa: BLE001 — never crash the engine
            return self._fallback(scenario, reason=f"{type(exc).__name__}: {exc}")

    # ── Core training + rollout ────────────────────────────────────────────────

    def _solve_with_torch(self, scenario: Scenario) -> Solution:
        t0 = time.perf_counter()
        cfg = _config(scenario)
        torch.manual_seed(cfg.seed)
        rng = np.random.default_rng(cfg.seed)

        sliced = scenario.slice_forecasts()
        district = _window_district(scenario, sliced.demand.cadence_minutes)
        env = EzcrossMultiAgentEnv(district, sliced)
        agent_names = [a.name for a in env.agents]
        n_agents = env.n_agents
        n_actions = env.n_actions

        agent_net = _AgentQNet(env.obs_size, n_actions, cfg.hidden)
        mixer = _MixingNet(n_agents, env.global_state_size, cfg.mixer_hidden)
        target_agent = _AgentQNet(env.obs_size, n_actions, cfg.hidden)
        target_mixer = _MixingNet(n_agents, env.global_state_size, cfg.mixer_hidden)
        target_agent.load_state_dict(agent_net.state_dict())
        target_mixer.load_state_dict(mixer.state_dict())

        params = list(agent_net.parameters()) + list(mixer.parameters())
        optimizer = torch.optim.Adam(params, lr=cfg.lr)
        buffer: list[dict[str, Any]] = []

        self._train(
            env=env,
            agent_names=agent_names,
            agent_net=agent_net,
            mixer=mixer,
            target_agent=target_agent,
            target_mixer=target_mixer,
            optimizer=optimizer,
            buffer=buffer,
            cfg=cfg,
            n_actions=n_actions,
            rng=rng,
        )

        dispatch = self._greedy_rollout(env, agent_names, agent_net)
        solve_time = round(time.perf_counter() - t0, 4)
        return self._build_solution(scenario, district, env, dispatch, cfg, solve_time)

    def _train(
        self,
        *,
        env: EzcrossMultiAgentEnv,
        agent_names: list[str],
        agent_net: Any,
        mixer: Any,
        target_agent: Any,
        target_mixer: Any,
        optimizer: Any,
        buffer: list[dict[str, Any]],
        cfg: _Config,
        n_actions: int,
        rng: np.random.Generator,
    ) -> None:
        updates = 0
        for episode in range(cfg.episodes):
            epsilon = cfg.epsilon_start + (cfg.epsilon_end - cfg.epsilon_start) * (
                episode / max(1, cfg.episodes - 1)
            )
            obs = env.reset()
            done = False
            while not done:
                state = list(env.global_state)
                obs_matrix = [list(obs[name]) for name in agent_names]
                with torch.no_grad():
                    q = agent_net(torch.tensor(obs_matrix, dtype=torch.float32))
                actions = self._select_actions(q, epsilon, n_actions, rng)
                action_map = {name: actions[i] for i, name in enumerate(agent_names)}
                out = env.step(action_map)
                next_state = list(env.global_state) if not out.terminated else state
                next_obs_matrix = (
                    [list(out.observations[name]) for name in agent_names]
                    if not out.terminated
                    else obs_matrix
                )
                buffer.append(
                    {
                        "obs": obs_matrix,
                        "state": state,
                        "actions": actions,
                        "reward": out.reward,
                        "next_obs": next_obs_matrix,
                        "next_state": next_state,
                        "done": float(out.terminated),
                    }
                )
                if len(buffer) > cfg.buffer_size:
                    buffer.pop(0)
                obs = out.observations
                done = out.terminated

                if len(buffer) >= cfg.batch_size:
                    self._learn(
                        buffer=buffer,
                        agent_net=agent_net,
                        mixer=mixer,
                        target_agent=target_agent,
                        target_mixer=target_mixer,
                        optimizer=optimizer,
                        cfg=cfg,
                        rng=rng,
                    )
                    updates += 1
                    if updates % cfg.target_update_every == 0:
                        target_agent.load_state_dict(agent_net.state_dict())
                        target_mixer.load_state_dict(mixer.state_dict())

    def _select_actions(
        self, q: Any, epsilon: float, n_actions: int, rng: np.random.Generator
    ) -> list[int]:
        greedy = q.argmax(dim=1).tolist()
        return [
            int(rng.integers(n_actions)) if rng.random() < epsilon else int(a)
            for a in greedy
        ]

    def _learn(
        self,
        *,
        buffer: list[dict[str, Any]],
        agent_net: Any,
        mixer: Any,
        target_agent: Any,
        target_mixer: Any,
        optimizer: Any,
        cfg: _Config,
        rng: np.random.Generator,
    ) -> None:
        idx = rng.choice(len(buffer), size=cfg.batch_size, replace=False)
        batch = [buffer[i] for i in idx]

        obs = torch.tensor([b["obs"] for b in batch], dtype=torch.float32)
        state = torch.tensor([b["state"] for b in batch], dtype=torch.float32)
        actions = torch.tensor([b["actions"] for b in batch], dtype=torch.int64)
        rewards = torch.tensor([b["reward"] for b in batch], dtype=torch.float32).view(
            -1, 1
        )
        next_obs = torch.tensor([b["next_obs"] for b in batch], dtype=torch.float32)
        next_state = torch.tensor([b["next_state"] for b in batch], dtype=torch.float32)
        dones = torch.tensor([b["done"] for b in batch], dtype=torch.float32).view(
            -1, 1
        )

        batch_n, n_agents, _ = obs.shape
        # Chosen-action Q per agent → (batch, n_agents)
        q_all = agent_net(obs.view(batch_n * n_agents, -1)).view(batch_n, n_agents, -1)
        chosen_q = q_all.gather(2, actions.unsqueeze(2)).squeeze(2)
        q_tot = mixer(chosen_q, state)

        with torch.no_grad():
            next_q_all = target_agent(next_obs.view(batch_n * n_agents, -1)).view(
                batch_n, n_agents, -1
            )
            next_max_q = next_q_all.max(dim=2)[0]
            target_q_tot = target_mixer(next_max_q, next_state)
            target = rewards + cfg.gamma * (1.0 - dones) * target_q_tot

        loss = ((q_tot - target) ** 2).mean()
        optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(
            list(agent_net.parameters()) + list(mixer.parameters()), 10.0
        )
        optimizer.step()

    def _greedy_rollout(
        self, env: EzcrossMultiAgentEnv, agent_names: list[str], agent_net: Any
    ) -> list[dict[str, float]]:
        obs = env.reset()
        records: list[dict[str, float]] = []
        done = False
        while not done:
            obs_matrix = [list(obs[name]) for name in agent_names]
            with torch.no_grad():
                q = agent_net(torch.tensor(obs_matrix, dtype=torch.float32))
            actions = {name: int(q[i].argmax()) for i, name in enumerate(agent_names)}
            out = env.step(actions)
            info = out.info
            buildings: dict[str, Any] = info["buildings"]  # type: ignore[assignment]
            charge = sum(float(b["charge_kw"]) for b in buildings.values())
            discharge = sum(float(b["discharge_kw"]) for b in buildings.values())
            soc = sum(float(b["soc_kwh"]) for b in buildings.values())
            records.append(
                {
                    "import_kw": float(info["import_kw"]),  # type: ignore[arg-type]
                    "export_kw": float(info["export_kw"]),  # type: ignore[arg-type]
                    "curtailed_kw": float(info["curtailed_kw"]),  # type: ignore[arg-type]
                    "charge_kw": charge,
                    "discharge_kw": discharge,
                    "soc_kwh": soc,
                }
            )
            obs = out.observations
            done = out.terminated
        return records

    # ── Solution assembly ──────────────────────────────────────────────────────

    def _build_solution(
        self,
        scenario: Scenario,
        district: District,
        env: EzcrossMultiAgentEnv,
        dispatch: list[dict[str, float]],
        cfg: _Config,
        solve_time_s: float,
    ) -> Solution:
        sliced = scenario.slice_forecasts()
        horizon = len(dispatch)
        dt_hours = sliced.demand.cadence_minutes / 60.0
        timestamps = list(sliced.demand.timestamps[:horizon])

        demand = [
            sum(
                float(b.energy_profile.values[t])
                for b in district.buildings
                if t < len(b.energy_profile.values)
            )
            for t in range(horizon)
        ]
        pv = [
            sum(
                float(b.pv_generation.values[t])
                for b in district.buildings
                if b.pv_generation is not None and t < len(b.pv_generation.values)
            )
            for t in range(horizon)
        ]
        grid_import = [r["import_kw"] for r in dispatch]
        grid_export = [r["export_kw"] for r in dispatch]
        charge = [r["charge_kw"] for r in dispatch]
        discharge = [r["discharge_kw"] for r in dispatch]
        soc = [r["soc_kwh"] for r in dispatch]
        curtailed = [r["curtailed_kw"] for r in dispatch]

        price = (
            [float(v) for v in sliced.price.values[:horizon]]
            if sliced.price is not None
            else [0.25] * horizon
        )
        export_price = (
            [float(v) for v in sliced.pricing_export.values[:horizon]]
            if sliced.pricing_export is not None
            else [0.08] * horizon
        )
        scalars = self._kpis(
            demand=demand,
            pv=pv,
            grid_import=grid_import,
            grid_export=grid_export,
            charge=charge,
            discharge=discharge,
            curtailed=curtailed,
            price=price,
            export_price=export_price,
            dt_hours=dt_hours,
            total_capacity_kwh=district.total_storage_kwh,
        )
        sequences = xr.Dataset(
            data_vars={
                "demand_kw": ("time", demand),
                "pv_kw": ("time", pv),
                "battery_charge_kw": ("time", charge),
                "battery_discharge_kw": ("time", discharge),
                "soc_kwh": ("time", soc),
                "grid_import_kw": ("time", grid_import),
                "grid_export_kw": ("time", grid_export),
                "curtailment_kw": ("time", curtailed),
            },
            coords={"time": timestamps},
        )
        return Solution(
            status=OptimisationStatus.FEASIBLE,
            sequences=sequences,
            scalars=scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description=(
                    "QMIX multi-agent RL: monotonic mixing of per-agent battery "
                    "Q-values for LEC transformer-aware coordination."
                ),
                solver="qmix-torch",
                supports_multi_building=True,
                supports_rl_step=True,
                requires_extras=("rl",),
                extra_info={
                    "solve_time_s": solve_time_s,
                    "episodes": cfg.episodes,
                    "n_agents": env.n_agents,
                    "seed": cfg.seed,
                },
            ),
        )

    def _kpis(
        self,
        *,
        demand: list[float],
        pv: list[float],
        grid_import: list[float],
        grid_export: list[float],
        charge: list[float],
        discharge: list[float],
        price: list[float],
        curtailed: list[float],
        export_price: list[float],
        dt_hours: float,
        total_capacity_kwh: float,
    ) -> dict[str, float]:
        total_import = sum(grid_import) * dt_hours
        total_export = sum(grid_export) * dt_hours
        total_pv = sum(pv) * dt_hours
        total_demand = sum(demand) * dt_hours
        cost = sum(
            imp * p * dt_hours - exp * ep * dt_hours
            for imp, exp, p, ep in zip(grid_import, grid_export, price, export_price)
        )
        total_curtailed = sum(curtailed) * dt_hours
        onsite_pv_used = max(0.0, total_pv - total_export - total_curtailed)
        peak_import = max(grid_import, default=0.0)
        no_storage_peak = max(
            (max(0.0, d - p) for d, p in zip(demand, pv)), default=0.0
        )
        throughput = (sum(charge) + sum(discharge)) * dt_hours
        return {
            "total_cost_eur": cost,
            "peak_import_kw": peak_import,
            "grid_import_kwh": total_import,
            "grid_export_kwh": total_export,
            "pv_generation_kwh": total_pv,
            "pv_curtailed_kwh": total_curtailed,
            "self_consumption_pct": (
                onsite_pv_used / total_pv * 100.0 if total_pv > 0 else 0.0
            ),
            "self_sufficiency_pct": (
                min(100.0, onsite_pv_used / total_demand * 100.0)
                if total_demand > 0
                else 0.0
            ),
            "bess_cycles": (
                throughput / (2.0 * total_capacity_kwh)
                if total_capacity_kwh > 0
                else 0.0
            ),
            "bess_utilisation_pct": (
                min(100.0, throughput / total_capacity_kwh * 100.0)
                if total_capacity_kwh > 0
                else 0.0
            ),
            "co2_kg": 0.0,
            "co2_reduction_kg": 0.0,
            "peak_reduction_pct": (
                (no_storage_peak - peak_import) / no_storage_peak * 100.0
                if no_storage_peak > 0
                else 0.0
            ),
        }

    def _fallback(self, scenario: Scenario, reason: str) -> Solution:
        """Fall back to DistrictMILP (then its own rule-based fallback)."""
        from ezcross_engine.algorithms.district_milp import DistrictMILP

        base = DistrictMILP().solve(scenario)
        return Solution(
            status=OptimisationStatus.FALLBACK,
            sequences=base.sequences,
            scalars=base.scalars,
            metadata=AlgorithmMetadata(
                name=self.name,
                description="QMIX fallback to district_milp.",
                solver=base.metadata.solver,
                supports_multi_building=True,
                supports_rl_step=True,
                requires_extras=("rl",),
                extra_info={
                    "fallback_reason": reason,
                    # district_milp can have fallen back in its turn.
                    "fallback_algorithm": base.metadata.extra_info.get(
                        "fallback_algorithm", "district_milp"
                    ),
                },
            ),
        )

    def metadata(self) -> AlgorithmMetadata:
        return AlgorithmMetadata(
            name=self.name,
            description=(
                "QMIX multi-agent RL for LEC battery coordination: parameter-"
                "shared per-agent Q-networks combined by a monotonic mixing "
                "network (hypernetworks on global state). Trains per solve()."
            ),
            solver="qmix-torch",
            supports_multi_building=True,
            supports_rl_step=True,
            requires_extras=("rl",),
            extra_info={"defaults": {k: v for k, v in _DEFAULTS.items()}},
        )
