import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional
from collections import deque

import numpy as np
import numpy.typing as npt
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.optim import Adam

from citylearn.agents.rbc import RBC
from citylearn.agents.rlc import RLC
from ..metalearn import MetaLearnEnv


def hard_update(target: torch.nn.Module, source: torch.nn.Module) -> None:
    for target_param, source_param in zip(target.parameters(), source.parameters()):
        target_param.data.copy_(source_param.data)


def soft_update(target: torch.nn.Module, source: torch.nn.Module, tau: float) -> None:
    for target_param, source_param in zip(target.parameters(), source.parameters()):
        target_param.data.copy_(target_param.data * (1.0 - tau) + source_param.data * tau)


class MADDPG(RLC):
    """Multi-Agent Deep Deterministic Policy Gradient for CityLearnEnv.

    This class follows the same CityLearn agent contract used by AAC-MADRL:
    - `predict(observations)` returns a list of continuous actions per building.
    - `update(...)` receives one CityLearn transition and performs replay-buffer
      updates when enough samples are available.
    - `learn(episodes=...)` is inherited from CityLearn's RLC base class.
    """

    def __init__(self, env: MetaLearnEnv, **kwargs: Any) -> None:
        super().__init__(env, **kwargs)

        lr = float(kwargs.pop("lr", 3e-4))
        self.lr_a = float(kwargs.pop("lr_a", lr))
        self.lr_c = float(kwargs.pop("lr_c", lr))

        self.hidden_dim = int(kwargs.pop("hidden_dim", 256))
        self.max_action = float(kwargs.pop("max_action", 1.0))
        self.noise_std_init = float(kwargs.pop("noise_std_init", 0.2))
        self.noise_std_min = float(kwargs.pop("noise_std_min", 0.05))
        self.noise_decay_steps = float(kwargs.pop("noise_decay_steps", 7.5e5))
        self.use_noise_decay = bool(kwargs.pop("use_noise_decay", True))
        self.use_grad_clip = bool(kwargs.pop("use_grad_clip", True))
        self.use_orthogonal_init = bool(kwargs.pop("use_orthogonal_init", True))

        wanted_device = kwargs.pop("device", "cuda")
        if wanted_device == "cuda" and torch.cuda.is_available():
            self.device = torch.device("cuda")
        elif wanted_device == "mps" and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            self.device = torch.device("mps")
        else:
            self.device = torch.device("cpu")

        self.nagents = len(self.action_space)
        self.noise_std = self.noise_std_init
        self.noise_std_decay = (self.noise_std_init - self.noise_std_min) / max(self.noise_decay_steps, 1.0)
        self.niter = 0

        self.actors: list[Actor] = []
        self.actor_targets: list[Actor] = []
        self.critics: list[CriticMADDPG] = []
        self.critic_targets: list[CriticMADDPG] = []
        self.actor_optimizers: list[Adam] = []
        self.critic_optimizers: list[Adam] = []

        self.set_networks()
        self.replay_buffer = ReplayBuffer(
            capacity=int(self.replay_buffer_capacity),
            n_agents=self.nagents,
            batch_size=int(self.batch_size),
        )

    @staticmethod
    def _finite_array(values, *, clip: float | None = None) -> np.ndarray:
        """Convert values to float32 and replace NaN/Inf with finite values."""
        arr = np.asarray(values, dtype=np.float32)
        if clip is None:
            arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
        else:
            arr = np.nan_to_num(arr, nan=0.0, posinf=clip, neginf=-clip)
            arr = np.clip(arr, -clip, clip)
        return arr.astype(np.float32, copy=False)

    @staticmethod
    def _finite_scalar(value: float) -> float:
        """Convert reward-like values to a safe finite float."""
        return float(np.nan_to_num(float(value), nan=0.0, posinf=0.0, neginf=0.0))

    @staticmethod
    def _all_tensors_finite(tensors: list[torch.Tensor]) -> bool:
        return all(torch.isfinite(t).all().item() for t in tensors)

    def set_networks(self, internal_observation_count: int | None = None) -> None:
        internal_observation_count = 0 if internal_observation_count is None else internal_observation_count
        self.obs_dims = [int(self.observation_dimension[i] + internal_observation_count) for i in range(self.nagents)]
        self.act_dims = [int(self.action_dimension[i]) for i in range(self.nagents)]

        for agent_id in range(self.nagents):
            actor = Actor(
                input_dim=self.obs_dims[agent_id],
                action_dim=self.act_dims[agent_id],
                hidden_dim=self.hidden_dim,
                max_action=self.max_action,
                use_orthogonal_init=self.use_orthogonal_init,
            ).to(self.device)
            actor_target = Actor(
                input_dim=self.obs_dims[agent_id],
                action_dim=self.act_dims[agent_id],
                hidden_dim=self.hidden_dim,
                max_action=self.max_action,
                use_orthogonal_init=self.use_orthogonal_init,
            ).to(self.device)
            hard_update(actor_target, actor)

            critic = CriticMADDPG(self.obs_dims, self.act_dims, self.hidden_dim, self.use_orthogonal_init).to(self.device)
            critic_target = CriticMADDPG(self.obs_dims, self.act_dims, self.hidden_dim, self.use_orthogonal_init).to(self.device)
            hard_update(critic_target, critic)

            self.actors.append(actor)
            self.actor_targets.append(actor_target)
            self.critics.append(critic)
            self.critic_targets.append(critic_target)
            self.actor_optimizers.append(Adam(actor.parameters(), lr=self.lr_a))
            self.critic_optimizers.append(Adam(critic.parameters(), lr=self.lr_c, weight_decay=1e-3))

    def predict(self, observations: list[list[float]], deterministic: bool | None = None) -> list[list[float]]:
        deterministic = False if deterministic is None else deterministic

        if self.time_step > self.end_exploration_time_step or deterministic:
            actions = self.get_post_exploration_prediction(observations, deterministic=deterministic)
        else:
            actions = self.get_exploration_prediction(observations)

        self.actions = actions
        self.next_time_step()
        return actions

    def get_post_exploration_prediction(
        self,
        observations: list[list[float]],
        deterministic: bool = False,
    ) -> list[list[float]]:
        """Actor action with optional Gaussian exploration noise.

        This matches the old MADDPG behavior: action = actor(obs) + N(0, noise_std).
        Observations are not normalized here; use NormalizedObservationWrapper outside
        the environment if normalized observations are desired.
        """
        actions = []
        for i, observation in enumerate(observations):
            obs = self.get_encoded_observations(i, observation)
            obs = self._finite_array(obs, clip=10.0)
            obs_t = torch.as_tensor(obs, dtype=torch.float32, device=self.device).unsqueeze(0)

            with torch.no_grad():
                action = self.actors[i](obs_t).squeeze(0).detach().cpu().numpy()

            action = self._finite_array(action, clip=self.max_action)

            if not deterministic:
                noise = np.random.normal(0.0, self.noise_std, size=self.act_dims[i]).astype(np.float32)
                action = action + noise

            action = self._finite_array(action, clip=self.max_action)
            actions.append(action.astype(float).tolist())

        if not deterministic:
            self._decay_noise()

        return actions

    def get_exploration_prediction(self, observations: list[list[float]]) -> list[list[float]]:
        """Old MADDPG-style exploration: actor action plus Gaussian noise."""
        return self.get_post_exploration_prediction(observations, deterministic=False)
        
        
    def update(
        self,
        observations: list[list[float]],
        actions: list[list[float]],
        reward: list[float],
        next_observations: list[list[float]],
        terminated: bool,
        truncated: bool,
    ) -> None:
        done = bool(terminated or truncated)
        self.update_buffer(observations, actions, reward, next_observations, done)

        if len(self.replay_buffer) < int(self.batch_size):
            return

        for _ in range(int(self.update_per_time_step)):
            sample = self.replay_buffer.sample(device=self.device)
            for agent_id in range(self.nagents):
                self.update_agent(agent_id, sample)
            self.update_all_targets()
            self.niter += 1

    def update_agent(self, agent_id: int, sample) -> None:
        obs_n, act_n, rew_n, next_obs_n, done_n = sample

        if not self._all_tensors_finite(obs_n + act_n + rew_n + next_obs_n + done_n):
            print(f"[warn] non-finite sample detected for agent {agent_id}; skipping update.")
            return

        with torch.no_grad():
            next_act_n = [self.actor_targets[i](next_obs_n[i]) for i in range(self.nagents)]
            if not self._all_tensors_finite(next_act_n):
                print(f"[warn] non-finite target action detected for agent {agent_id}; skipping update.")
                return
            target_q = self.critic_targets[agent_id](next_obs_n, next_act_n)
            y = rew_n[agent_id] + self.discount * (1.0 - done_n[agent_id]) * target_q
            if not torch.isfinite(y).all().item():
                print(f"[warn] non-finite target Q detected for agent {agent_id}; skipping update.")
                return

        current_q = self.critics[agent_id](obs_n, act_n)
        critic_loss = F.mse_loss(current_q, y)
        if not torch.isfinite(critic_loss).item():
            print(f"[warn] non-finite critic loss detected for agent {agent_id}; skipping update.")
            return

        self.critic_optimizers[agent_id].zero_grad()
        critic_loss.backward()
        if self.use_grad_clip:
            torch.nn.utils.clip_grad_norm_(self.critics[agent_id].parameters(), 10.0)
        self.critic_optimizers[agent_id].step()

        current_actions = [a.detach().clone() for a in act_n]
        current_actions[agent_id] = self.actors[agent_id](obs_n[agent_id])
        if not self._all_tensors_finite(current_actions):
            print(f"[warn] non-finite actor action detected for agent {agent_id}; skipping actor update.")
            return

        actor_loss = -self.critics[agent_id](obs_n, current_actions).mean()
        if not torch.isfinite(actor_loss).item():
            print(f"[warn] non-finite actor loss detected for agent {agent_id}; skipping actor update.")
            return

        self.actor_optimizers[agent_id].zero_grad()
        actor_loss.backward()
        if self.use_grad_clip:
            torch.nn.utils.clip_grad_norm_(self.actors[agent_id].parameters(), 0.5)
        self.actor_optimizers[agent_id].step()

    def update_all_targets(self) -> None:
        for agent_id in range(self.nagents):
            soft_update(self.actor_targets[agent_id], self.actors[agent_id], self.tau)
            soft_update(self.critic_targets[agent_id], self.critics[agent_id], self.tau)

    def update_buffer(self, observations, actions, reward, next_observations, done) -> None:
        """Encode and store one multi-agent transition without internal normalization."""
        encoded_obs, encoded_next_obs, rewards = [], [], []

        for i, (obs, next_obs, rew) in enumerate(zip(observations, next_observations, reward)):
            obs = self._finite_array(self.get_encoded_observations(i, obs), clip=10.0)
            next_obs = self._finite_array(self.get_encoded_observations(i, next_obs), clip=10.0)
            encoded_obs.append(obs)
            encoded_next_obs.append(next_obs)
            rewards.append(self._finite_scalar(rew))

        safe_actions = [self._finite_array(action, clip=self.max_action) for action in actions]
        self.replay_buffer.push(encoded_obs, safe_actions, rewards, encoded_next_obs, done)

    def _maybe_fit_normalizers(self) -> None:
        """Disabled: observations should be normalized by the environment wrapper if needed."""
        return

    def get_encoded_observations(self, index: int, observations: list[float]) -> npt.NDArray[np.float32]:
        encoded = np.hstack(self.encoders[index] * np.asarray(observations, dtype=float))
        encoded = [v for v in encoded if v is not None]
        return self._finite_array(encoded, clip=10.0)

    def _decay_noise(self) -> None:
        if not self.use_noise_decay:
            return
        self.noise_std = max(self.noise_std_min, self.noise_std - self.noise_std_decay)

    def save_models(self, zip_path: str = "maddpg.zip", dtype: Optional[str] = None) -> str:
        def to_torch_dtype(name: Optional[str]):
            if name is None:
                return None
            name = name.lower()
            if name in ("fp16", "float16"):
                return torch.float16
            if name in ("bf16", "bfloat16"):
                return torch.bfloat16
            if name in ("fp32", "float32"):
                return torch.float32
            raise ValueError(f"Unsupported dtype: {name}")

        target_dtype = to_torch_dtype(dtype)

        def cast_state_dict(state_dict):
            if target_dtype is None:
                return state_dict
            return {k: (v.to(target_dtype) if torch.is_floating_point(v) else v) for k, v in state_dict.items()}

        zip_path_obj = Path(zip_path)
        zip_path_obj.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir)
            metadata_dir = out_dir / "metadata"
            metadata_dir.mkdir(parents=True, exist_ok=True)
            config = {
                "obs_dims": self.obs_dims,
                "act_dims": self.act_dims,
                "hidden_dim": self.hidden_dim,
                "max_action": self.max_action,
                "normalization": "none",
            }
            (metadata_dir / "config.json").write_text(json.dumps(config, indent=2))

            for i in range(self.nagents):
                torch.save(cast_state_dict(self.actors[i].state_dict()), out_dir / f"actor_{i}.pt")
                torch.save(cast_state_dict(self.actor_targets[i].state_dict()), out_dir / f"actor_target_{i}.pt")
                torch.save(cast_state_dict(self.critics[i].state_dict()), out_dir / f"critic_{i}.pt")
                torch.save(cast_state_dict(self.critic_targets[i].state_dict()), out_dir / f"critic_target_{i}.pt")

            with zipfile.ZipFile(zip_path_obj, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for path in out_dir.rglob("*"):
                    if path.is_file():
                        zf.write(path, path.relative_to(out_dir))

        print(f".... MADDPG models saved in ZIP: {zip_path_obj} ....")
        return str(zip_path_obj)

    def load_models(self, zip_path: str, map_location: Optional[str] = None, strict: bool = True) -> None:
        zip_path_obj = Path(zip_path)
        if not zip_path_obj.exists():
            raise FileNotFoundError(f"Zip not found: {zip_path_obj}")

        map_location = map_location or str(self.device)
        with tempfile.TemporaryDirectory() as tmpdir:
            with zipfile.ZipFile(zip_path_obj, "r") as zf:
                zf.extractall(tmpdir)
            tmp = Path(tmpdir)

            config_path = tmp / "metadata" / "config.json"
            if config_path.exists():
                _ = json.loads(config_path.read_text())

            rx = re.compile(r"actor_(\d+)\.pt")
            indices = sorted(int(m.group(1)) for p in tmp.rglob("actor_*.pt") if (m := rx.fullmatch(p.name)))
            if not indices:
                indices = list(range(self.nagents))

            for i in indices:
                if i >= self.nagents:
                    continue
                self.actors[i].load_state_dict(torch.load(tmp / f"actor_{i}.pt", map_location=map_location), strict=strict)
                self.actor_targets[i].load_state_dict(torch.load(tmp / f"actor_target_{i}.pt", map_location=map_location), strict=strict)
                self.critics[i].load_state_dict(torch.load(tmp / f"critic_{i}.pt", map_location=map_location), strict=strict)
                self.critic_targets[i].load_state_dict(torch.load(tmp / f"critic_target_{i}.pt", map_location=map_location), strict=strict)

        print(f".... MADDPG models loaded from ZIP: {zip_path_obj} ....")


class MADDPG_RBC(MADDPG):
    """MADDPG variant that uses CityLearn RBC during exploration."""

    def __init__(self, env: MetaLearnEnv, rbc: RBC | None = None, **kwargs: Any) -> None:
        super().__init__(env, **kwargs)
        self.rbc = rbc if isinstance(rbc, RBC) else RBC(self.env, **kwargs) if rbc is None else rbc(self.env, **kwargs)

    def get_exploration_prediction(self, observations: list[list[float]]) -> list[list[float]]:
        return self.rbc.predict(observations)




class ReplayBuffer:
    """Stores full multi-agent transitions.

    Each item is a tuple of lists:
    (obs_n, action_n, reward_n, next_obs_n, done_n), where every list has one
    entry per CityLearn building/agent.
    """

    def __init__(self, capacity: int, n_agents: int, batch_size: int) -> None:
        self.capacity = int(capacity)
        self.n_agents = int(n_agents)
        self.batch_size = int(batch_size)
        self.buffer: deque[tuple[Any, Any, Any, Any, Any]] = deque(maxlen=self.capacity)

    def __len__(self) -> int:
        return len(self.buffer)

    def push(self, observations, actions, rewards, next_observations, done) -> None:
        if isinstance(done, (bool, np.bool_)):
            done_n = [bool(done)] * self.n_agents
        else:
            done_n = [bool(d) for d in done]

        self.buffer.append((
            [np.asarray(o, dtype=np.float32) for o in observations],
            [np.asarray(a, dtype=np.float32) for a in actions],
            [float(r) for r in rewards],
            [np.asarray(o, dtype=np.float32) for o in next_observations],
            done_n,
        ))

    def sample(self, device: torch.device | str = "cpu"):
        if len(self.buffer) == 0:
            raise ValueError("Cannot sample from an empty replay buffer.")

        replace = len(self.buffer) < self.batch_size
        indices = np.random.choice(len(self.buffer), size=self.batch_size, replace=replace)
        samples = [self.buffer[int(i)] for i in indices]

        obs_n, act_n, rew_n, next_obs_n, done_n = [], [], [], [], []
        for agent_id in range(self.n_agents):
            obs_n.append(torch.as_tensor(np.asarray([s[0][agent_id] for s in samples]), dtype=torch.float32, device=device))
            act_n.append(torch.as_tensor(np.asarray([s[1][agent_id] for s in samples]), dtype=torch.float32, device=device))
            rew_n.append(torch.as_tensor(np.asarray([[s[2][agent_id]] for s in samples]), dtype=torch.float32, device=device))
            next_obs_n.append(torch.as_tensor(np.asarray([s[3][agent_id] for s in samples]), dtype=torch.float32, device=device))
            done_n.append(torch.as_tensor(np.asarray([[float(s[4][agent_id])] for s in samples]), dtype=torch.float32, device=device))

        return obs_n, act_n, rew_n, next_obs_n, done_n



def orthogonal_init(layer: nn.Module, gain: float = 1.0) -> None:
    """Apply orthogonal initialization to Linear layers."""
    for name, param in layer.named_parameters():
        if "bias" in name:
            nn.init.constant_(param, 0.0)
        elif "weight" in name:
            nn.init.orthogonal_(param, gain=gain)


class Actor(nn.Module):
    """Per-agent deterministic policy network.

    The network outputs values in [-max_action, max_action]. CityLearn actions
    are typically bounded in [-1, 1], so max_action defaults to 1.0 in the
    training script.
    """

    def __init__(
        self,
        input_dim: int,
        action_dim: int,
        hidden_dim: int = 256,
        max_action: float = 1.0,
        use_orthogonal_init: bool = True,
    ) -> None:
        super().__init__()
        self.max_action = float(max_action)
        self.fc1 = nn.Linear(input_dim, hidden_dim)
        self.fc2 = nn.Linear(hidden_dim, hidden_dim)
        self.fc3 = nn.Linear(hidden_dim, hidden_dim)
        self.fc4 = nn.Linear(hidden_dim, action_dim)

        if use_orthogonal_init:
            orthogonal_init(self.fc1)
            orthogonal_init(self.fc2)
            orthogonal_init(self.fc3)
            orthogonal_init(self.fc4, gain=0.01)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = F.relu(self.fc1(x))
        x = F.relu(self.fc2(x))
        x = F.relu(self.fc3(x))
        return self.max_action * torch.tanh(self.fc4(x))


class CriticMADDPG(nn.Module):
    """Centralized critic for one MADDPG agent.

    It receives the concatenated observations and actions of all agents, and
    returns Q_i(s_1, ..., s_N, a_1, ..., a_N) for one controlled agent.
    """

    def __init__(
        self,
        obs_dims: list[int],
        action_dims: list[int],
        hidden_dim: int = 256,
        use_orthogonal_init: bool = True,
    ) -> None:
        super().__init__()
        input_dim = int(sum(obs_dims) + sum(action_dims))
        self.fc1 = nn.Linear(input_dim, hidden_dim)
        self.fc2 = nn.Linear(hidden_dim, hidden_dim)
        self.fc3 = nn.Linear(hidden_dim, hidden_dim)
        self.fc4 = nn.Linear(hidden_dim, 1)

        if use_orthogonal_init:
            orthogonal_init(self.fc1)
            orthogonal_init(self.fc2)
            orthogonal_init(self.fc3)
            orthogonal_init(self.fc4)

    def forward(self, observations: list[torch.Tensor], actions: list[torch.Tensor]) -> torch.Tensor:
        obs = torch.cat(observations, dim=1)
        act = torch.cat(actions, dim=1)
        x = torch.cat([obs, act], dim=1)
        x = F.relu(self.fc1(x))
        x = F.relu(self.fc2(x))
        x = F.relu(self.fc3(x))
        return self.fc4(x)
