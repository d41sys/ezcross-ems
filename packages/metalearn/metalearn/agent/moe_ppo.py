"""Soft MoE actor + dense critic for SB3 2.x, flat Box observations/actions.

The regularized trainer keeps the ordinary Gaussian PPO action likelihood.
No routing samples, dropout, BatchNorm, or changes to the environment.
Run `python moe_ppo.py` for a synthetic train/save/load smoke test.
"""
import math
import numpy as np
import torch
from torch import nn
from gymnasium import spaces
from stable_baselines3 import PPO
from stable_baselines3.common.policies import ActorCriticPolicy
from stable_baselines3.common.utils import explained_variance


def mlp(input_dim, widths):
    layers = []
    for width in widths:
        layers.extend([nn.Linear(input_dim, width), nn.Tanh()])
        input_dim = width
    return nn.Sequential(*layers)


class MoEExtractor(nn.Module):
    def __init__(self, input_dim, n_experts, hidden_dim, latent_dim, temperature):
        super().__init__()
        self.latent_dim_pi = self.latent_dim_vf = latent_dim
        self.temperature = temperature
        self.experts = nn.ModuleList([
            mlp(input_dim, [hidden_dim, latent_dim])
            for _ in range(n_experts)
        ])
        self.router = nn.Sequential(
            nn.Linear(input_dim, hidden_dim), nn.Tanh(),
            nn.Linear(hidden_dim, n_experts),
        )
        self.critic = mlp(input_dim, [hidden_dim, latent_dim])

    def gates(self, features):
        return (self.router(features) / self.temperature).softmax(dim=-1)

    def forward_actor(self, features):
        weights = self.gates(features)
        outputs = torch.stack([expert(features) for expert in self.experts], dim=1)
        return (weights.unsqueeze(-1) * outputs).sum(dim=1)

    def forward_critic(self, features):
        return self.critic(features)

    def forward(self, features):
        return self.forward_actor(features), self.forward_critic(features)


class MoEPolicy(ActorCriticPolicy):
    def __init__(self, *args, n_experts=4, hidden_dim=64, latent_dim=64,
                 temperature=1.0, **kwargs):
        if any(not isinstance(v, int) or v < 1
               for v in (n_experts, hidden_dim, latent_dim)):
            raise ValueError("Expert count and layer sizes must be positive integers.")
        if not math.isfinite(temperature) or temperature <= 0:
            raise ValueError("temperature must be positive and finite.")
        self.moe_config = dict(n_experts=n_experts, hidden_dim=hidden_dim,
                               latent_dim=latent_dim, temperature=temperature)
        if kwargs.get("net_arch") not in (None, []):
            raise ValueError("Use hidden_dim/latent_dim instead of net_arch.")
        kwargs["net_arch"] = []
        kwargs.setdefault("log_std_init", -0.5)
        super().__init__(*args, **kwargs)
        if (not isinstance(self.observation_space, spaces.Box)
                or len(self.observation_space.shape) != 1
                or not isinstance(self.action_space, spaces.Box)
                or self.use_sde):
            raise ValueError("Use flat Box observations, Box actions, and use_sde=False.")

    def _build_mlp_extractor(self):
        self.mlp_extractor = MoEExtractor(self.features_dim, **self.moe_config)

    def _build(self, lr_schedule):
        super()._build(lr_schedule)
        # Near-uniform but state-dependent initial routing; experts remain distinct.
        nn.init.normal_(self.mlp_extractor.router[-1].weight, std=0.01)
        nn.init.zeros_(self.mlp_extractor.router[-1].bias)

    def _get_constructor_parameters(self):
        return {**super()._get_constructor_parameters(), **self.moe_config}

    def routing_terms(self, observations):
        features = self.extract_features(observations)
        if isinstance(features, tuple):
            features = features[0]
        weights = self.mlp_extractor.gates(features)
        usage = weights.mean(dim=0)
        # Zero when average usage is uniform; discourages expert starvation.
        balance = weights.shape[-1] * usage.square().sum() - 1.0
        entropy = -(weights * weights.clamp_min(1e-8).log()).sum(dim=-1).mean()
        return balance, entropy, usage

    @torch.no_grad()
    def routing_weights(self, observation):
        """Accept a normalized observation or batch, return shape (batch, K)."""
        obs, _ = self.obs_to_tensor(observation)
        features = self.extract_features(obs)
        if isinstance(features, tuple):
            features = features[0]
        return self.mlp_extractor.gates(features).cpu().numpy()


class MoEPPO(PPO):
    """PPO with routing terms in the SAME minibatch gradient update.

    gate_entropy_coef > 0 encourages diffuse routing; < 0 encourages sharper
    routing. Default 0 avoids forcing every state to use every expert equally.
    Uses SB3's rollout collection, GAE, action distribution, and serialization.
    """
    def __init__(self, *args, balance_coef=0.01, gate_entropy_coef=0.0, **kwargs):
        if not math.isfinite(balance_coef) or balance_coef < 0:
            raise ValueError("balance_coef must be finite and nonnegative.")
        if not math.isfinite(gate_entropy_coef):
            raise ValueError("gate_entropy_coef must be finite.")
        self.balance_coef = balance_coef
        self.gate_entropy_coef = gate_entropy_coef
        super().__init__(*args, **kwargs)

    def train(self):
        if not isinstance(self.policy, MoEPolicy):
            raise TypeError("MoEPPO requires MoEPolicy.")
        self.policy.set_training_mode(True)
        self._update_learning_rate(self.policy.optimizer)
        epsilon = self.clip_range(self._current_progress_remaining)
        value_clip = (None if self.clip_range_vf is None else
                      self.clip_range_vf(self._current_progress_remaining))
        metrics, usages = [], []
        stop = False
        for _ in range(self.n_epochs):
            for batch in self.rollout_buffer.get(self.batch_size):
                values, logp, entropy = self.policy.evaluate_actions(
                    batch.observations, batch.actions
                )
                values = values.flatten()
                advantage = batch.advantages
                if self.normalize_advantage and advantage.numel() > 1:
                    advantage = (advantage - advantage.mean()) / (advantage.std() + 1e-8)
                log_ratio = logp - batch.old_log_prob
                ratio = log_ratio.exp()
                kl = (ratio.detach() - 1 - log_ratio.detach()).mean().item()
                if self.target_kl is not None and kl > 1.5 * self.target_kl:
                    stop = True
                    break

                surrogate = torch.minimum(
                    ratio * advantage,
                    ratio.clamp(1 - epsilon, 1 + epsilon) * advantage,
                )
                policy_loss = -surrogate.mean()
                prediction = values if value_clip is None else batch.old_values + (
                    values - batch.old_values
                ).clamp(-value_clip, value_clip)
                value_loss = (prediction - batch.returns).square().mean()
                entropy_loss = logp.mean() if entropy is None else -entropy.mean()
                balance, gate_entropy, usage = self.policy.routing_terms(batch.observations)
                loss = (policy_loss + self.vf_coef * value_loss
                        + self.ent_coef * entropy_loss
                        + self.balance_coef * balance
                        - self.gate_entropy_coef * gate_entropy)
                self.policy.optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.policy.parameters(), self.max_grad_norm)
                self.policy.optimizer.step()

                metrics.append({
                    "policy_gradient_loss": policy_loss.item(),
                    "value_loss": value_loss.item(), "entropy_loss": entropy_loss.item(),
                    "loss": loss.item(), "approx_kl": kl,
                    "clip_fraction": ((ratio.detach() - 1).abs() > epsilon).float().mean().item(),
                    "routing_balance": balance.item(), "routing_entropy": gate_entropy.item(),
                })
                usages.append(usage.detach().cpu().numpy())
            self._n_updates += 1
            if stop:
                break
        if metrics:
            for key in metrics[0]:
                self.logger.record(f"train/{key}", np.mean([m[key] for m in metrics]))
            for i, usage in enumerate(np.mean(usages, axis=0)):
                self.logger.record(f"moe/expert_{i}_usage", float(usage))
        self.logger.record("train/early_stop_kl", float(stop))
        self.logger.record("train/n_updates", self._n_updates, exclude="tensorboard")
        self.logger.record("train/clip_range", epsilon)
        self.logger.record("train/std", self.policy.log_std.exp().mean().item())
        self.logger.record("train/explained_variance", explained_variance(
            self.rollout_buffer.values.flatten(), self.rollout_buffer.returns.flatten()
        ))


def smoke_test():
    """Synthetic wiring check; does not validate AggregatorEnv or profitability."""
    import tempfile
    from pathlib import Path
    import gymnasium as gym

    env = gym.make("Pendulum-v1")
    try:
        model = MoEPPO(MoEPolicy, env, n_steps=64, batch_size=32, n_epochs=2,
                       seed=42, device="cpu", target_kl=0.02,
                       policy_kwargs=dict(n_experts=3, hidden_dim=16, latent_dim=16))
        expert = model.policy.mlp_extractor.experts[0][0].weight.detach().clone()
        router = model.policy.mlp_extractor.router[-1].weight.detach().clone()
        model.learn(total_timesteps=128)
        assert not torch.equal(expert, model.policy.mlp_extractor.experts[0][0].weight)
        assert not torch.equal(router, model.policy.mlp_extractor.router[-1].weight)
        obs, _ = env.reset(seed=42)
        action, _ = model.predict(obs, deterministic=True)
        weights = model.policy.routing_weights(obs)
        np.testing.assert_allclose(weights.sum(axis=-1), 1, atol=1e-6)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.zip"
            model.save(path)
            restored = MoEPPO.load(path, env=env, device="cpu")
            np.testing.assert_allclose(action, restored.predict(obs, deterministic=True)[0])
            np.testing.assert_allclose(weights, restored.policy.routing_weights(obs))
            assert restored.balance_coef == model.balance_coef
        print("Passed: training, expert/router updates, save/load, deterministic prediction.")
    finally:
        env.close()


if __name__ == "__main__":
    smoke_test()