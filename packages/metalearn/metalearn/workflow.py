"""DRL training and evaluation for the revised AggregatorEnv and utilities.

main.py calls train_drl() followed by evaluate_drl(). Evaluation loads settings
and the optional normalizer from the training run; it never refits on test data.
All stop indices are exclusive. Grid/market settings use kW; step energy is kWh.

Expert optimization remains in its agent module. evaluate_policy() and
save_results() are reusable for compatible sequential policies.

Training uses sequential episodes because random sampling in the supplied
base.py excludes the last episode. The supplied metalearn.py also ignores the
constructor seed when initializing schema/device parameters; that separate core
issue is not fixed here. Run directories must be new to prevent overwriting.
"""
import json
import os
import random
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from numbers import Integral

import numpy as np
import pandas as pd

from .metalearn import MetaLearnEnv
from .utils.util_optimizer import (
    OptimizerSettings, ObservationNormalizer, fit_normalizer, normalize_mode,
)


@dataclass(frozen=True)
class RunConfig:
    dataset: str
    buildings: tuple[str, ...]
    operating_mode: str = "MultiMarketCost"
    episode_steps: int = 96
    seconds_per_time_step: float = 900
    seed: int = 42
    algorithm: str = "PPO"
    device: str = "auto"
    train_start: int = 0
    train_stop: int = 35040
    total_timesteps: int = 120000
    normalize: bool = True
    central_agent: bool = True
    observation_variant: int = 1
    soc_init_mode: str = "mixed"

    def __post_init__(self):
        if self.observation_variant not in (1, 2, 3, 4, 5):
            raise ValueError("observation_variant must be 1, 2, 3, 4 or 5.")
        if self.soc_init_mode not in ("mixed", "fixed", "random"):
            raise ValueError("soc_init_mode must be mixed, fixed or random.")
        if (not self.buildings or isinstance(self.buildings, str)
                or any(not isinstance(name, str) or not name for name in self.buildings)
                or len(set(self.buildings)) != len(self.buildings)):
            raise ValueError("Provide nonempty, unique building names.")
        if self.operating_mode not in (
            "ImbalanceVolume", "ImbalanceCost", "MultiMarketCost"
        ):
            raise ValueError("Unknown operating_mode.")
        object.__setattr__(self, "buildings", tuple(self.buildings))
        for name in ("episode_steps", "total_timesteps", "train_start", "train_stop", "seed"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, Integral):
                raise ValueError(f"{name} must be an integer.")
        if self.algorithm not in ("PPO", "MoE-PPO"):
            raise ValueError("algorithm must be PPO or MoE-PPO.")
        if self.device not in ("auto", "cpu", "cuda"):
            raise ValueError("device must be auto, cpu or cuda.")
        if self.episode_steps <= 0 or self.total_timesteps <= 0:
            raise ValueError("Episode length and training timesteps must be positive.")
        if not np.isfinite(self.seconds_per_time_step) or self.seconds_per_time_step < 1:
            raise ValueError("Timestep duration must be finite and at least one second.")
        if not 0 <= self.train_start < self.train_stop:
            raise ValueError("Require 0 <= train_start < train_stop.")
        if not 0 <= self.seed < 2**32:
            raise ValueError("Seed must lie in [0, 2**32).")


def save_json(path, values):
    """Save configuration dictionaries, paths, arrays and types as strict JSON.

    Positive infinity is stored as null, matching unlimited-limit semantics.
    """
    def convert(value):
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [convert(item) for item in value]
        if isinstance(value, np.ndarray):
            return convert(value.tolist())
        if isinstance(value, np.generic):
            return convert(value.item())
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, type):
            return f"{value.__module__}.{value.__qualname__}"
        if isinstance(value, float) and np.isposinf(value):
            return None
        return value

    Path(path).write_text(json.dumps(convert(values), indent=2, allow_nan=False),
                          encoding="utf-8")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def effective_settings(config, settings):
    """Align the simulation horizon and market availability with the run."""
    if settings.time_steps not in (None, config.episode_steps):
        raise ValueError("settings.time_steps must match episode_steps or be None.")
    if settings.intraday_market_limit != 0:
        raise ValueError("The supplied implementations require intraday_market_limit=0.")
    if normalize_mode(settings.scheduling_mode) == "building" and len(config.buildings) != 1:
        raise ValueError("DRL building mode requires exactly one building.")
    return replace(
        settings, time_steps=config.episode_steps,
        scheduling_mode=normalize_mode(settings.scheduling_mode),
        balancing_market_limit=(settings.balancing_market_limit
                                if config.operating_mode == "MultiMarketCost" else 0),
    )


def create_env(config, start, stop, *, central_agent=None):
    """Create a scenario source with deterministic, inclusive episode windows."""
    _check_window(start, stop)
    episodes = [(t, min(t + config.episode_steps, stop) - 1)
                for t in range(start, stop, config.episode_steps)]
    env = MetaLearnEnv(
        config.dataset, central_agent=(config.central_agent if central_agent is None else central_agent),
        buildings=list(config.buildings),
        simulation_start_time_step=start, simulation_end_time_step=stop - 1,
        episode_time_steps=episodes,
        seconds_per_time_step=config.seconds_per_time_step,
        rolling_episode_split=False, random_episode_split=False,
        random_seed=config.seed,
    )
    if set(b.name for b in env.buildings) != set(config.buildings):
        env.close()
        raise ValueError("Dataset did not resolve all requested buildings.")
    env.episode_tracker.reset_episode_index()
    return env


def _check_window(start, stop):
    if (any(isinstance(value, bool) or not isinstance(value, Integral)
            for value in (start, stop)) or not 0 <= start < stop):
        raise ValueError("Require integer indices with 0 <= start < stop.")


def _check_episode(meta_env, start, end):
    tracker = meta_env.episode_tracker
    if (tracker.episode_start_time_step, tracker.episode_end_time_step) != (start, end):
        raise RuntimeError("Unexpected evaluation episode order.")


def algorithm_spec(algorithm, *, local=False):
    """Construct/load the same model class; imports stay inside the DRL path."""
    if local:
        from .agent.local_policy import LocalPolicy, LocalMoEPolicy
        model_class, _, defaults = algorithm_spec(algorithm)
        return model_class, LocalPolicy if algorithm == "PPO" else LocalMoEPolicy, defaults
    if algorithm == "PPO":
        import torch
        from stable_baselines3 import PPO
        return PPO, "MlpPolicy", {
            "policy_kwargs": {"net_arch": {"pi": [400, 300], "vf": [400, 300]},
                              "activation_fn": torch.nn.Tanh},
        }
    if algorithm == "MoE-PPO":
        from .agent.moe_ppo import MoEPPO, MoEPolicy
        return MoEPPO, MoEPolicy, {
            "policy_kwargs": {"n_experts": 4, "hidden_dim": 64, "latent_dim": 64,
                              "temperature": 1.0, "log_std_init": -0.5},
            "balance_coef": 0.01, "gate_entropy_coef": 0.0, "target_kl": 0.02,
        }
    raise ValueError(f"Unknown DRL algorithm: {algorithm}")


def _new_run(path, config, settings, method, **metadata):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=False)
    save_json(path / "run_config.json", {
        "config": asdict(config), "settings": asdict(settings),
        "method": method, **metadata,
    })
    return path


def train_drl(config, settings, run_dir, *, model_kwargs=None):
    """Train PPO/MoE-PPO and save a complete run. No test data is read.

    model_kwargs overrides training defaults; policy_kwargs is merged separately.
    Seed, device and environment are controlled by config/the workflow.
    """
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import torch
    from .env.aggregator_env import AggregatorEnv

    random.seed(config.seed)
    np.random.seed(config.seed)
    torch.manual_seed(config.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(config.seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    torch.use_deterministic_algorithms(True)

    settings = effective_settings(config, settings)
    local = not config.central_agent and len(config.buildings) > 1
    model_class, policy, defaults = algorithm_spec(config.algorithm, local=local)
    parameters = dict(learning_rate=3e-4, n_steps=1024, batch_size=128,
                      n_epochs=10, gamma=0.99, gae_lambda=0.95, clip_range=0.2,
                      ent_coef=0.0, vf_coef=0.5, max_grad_norm=0.5, verbose=1)
    parameters.update(defaults)
    overrides = dict(model_kwargs or {})
    if {"env", "policy", "seed", "device"} & overrides.keys():
        raise ValueError("Set environment, algorithm, seed and device through config.")
    parameters["policy_kwargs"] = {
        **parameters.get("policy_kwargs", {}), **overrides.pop("policy_kwargs", {})
    }
    parameters.update(overrides)
    if local:
        parameters["policy_kwargs"]["n_buildings"] = len(config.buildings)
    terminal = ("soft_penalty" if settings.terminal_soc_penalty > 0
                and config.operating_mode != "ImbalanceVolume" else "none")
    volume_mapping = (AggregatorEnv.VOLUME_ACTION_MAPPING
                      if config.normalize and config.operating_mode == "ImbalanceVolume" else None)
    initial_soc_sampling = {
        "mixed": "configured_or_uniform", "fixed": "configured", "random": "uniform",
    }[config.soc_init_mode]
    run_dir = _new_run(run_dir, config, settings, "drl", model_parameters=parameters,
                       terminal_soc_rule=terminal, episode_sampling="sequential",
                       normalized_volume_action_mapping=volume_mapping,
                       initial_soc_sampling=initial_soc_sampling,
                       decision_scope=("local_actors_shared_reward" if local
                                       else "aggregate_action_with_fixed_allocation"))
    meta_env = env = None
    try:
        meta_env = create_env(config, config.train_start, config.train_stop)
        normalizer = None
        if config.normalize:
            normalizer = ({name: fit_normalizer(meta_env, config.episode_steps, config.seed,
                                                building_name=name)
                           for name in config.buildings} if local else
                          fit_normalizer(meta_env, config.episode_steps, config.seed))
        env = AggregatorEnv(meta_env, settings, normalizer=normalizer,
                            operating_mode=config.operating_mode, normalize=config.normalize,
                            central_agent=config.central_agent,
                            observation_variant=config.observation_variant,
                            soc_init_mode=config.soc_init_mode)
        saved = load_json(run_dir / "run_config.json")
        saved["settings"] = asdict(env.settings)
        save_json(run_dir / "run_config.json", saved)
        env.action_space.seed(config.seed)
        # Persist preprocessing before training so it is never fitted on test data.
        save_json(run_dir / "normalizer.json", {
            "low": normalizer.low if normalizer is not None and not local else None,
            "high": normalizer.high if normalizer is not None and not local else None,
            "local": ({name: asdict(item) for name, item in normalizer.items()}
                      if local and normalizer is not None else None),
            "building_order": list(env.batteries),
            "batteries": {name: asdict(battery) for name, battery in env.batteries.items()},
            "full_observation_names": list(env.OBSERVATIONS),
            "observation_names": list(env.observation_names),
            "dt": env.dt,
        })
        model = model_class(policy, env, seed=config.seed, device=config.device,
                            **parameters)
        model.learn(total_timesteps=config.total_timesteps)
        model.save(run_dir / "model.zip")
        save_json(run_dir / "training_summary.json", {
            "requested_timesteps": config.total_timesteps,
            "actual_timesteps": int(model.num_timesteps),
        })
    finally:
        if env is not None:
            env.close()
        if meta_env is not None:
            meta_env.close()
    return run_dir


def evaluate_policy(env, policy, *, seed=42, method="drl", algorithm="",
                    continuous_soc=True):
    """Evaluate consecutive days with continuous SOC, regardless of training resets.

    Start from configured initial energy, then preserve live batteries at every
    day boundary. Evaluation disables terminal SOC penalties. The legacy keyword
    is retained, but False is rejected rather than silently breaking continuity.

    policy.predict(observation, deterministic=True) must return (action, state).
    Stateful adapters may implement reset(), called at each episode start.
    The caller owns environment construction, normalization and cleanup.
    """
    meta_env = env.meta_env
    if not continuous_soc:
        raise ValueError("Evaluation requires continuous_soc=True.")
    if meta_env.random_episode_split:
        raise ValueError("Evaluation requires sequential episodes.")
    meta_env.episode_tracker.reset_episode_index()
    portfolio, buildings = [], []
    previous_end = None
    for episode, (start, end) in enumerate(meta_env.episode_time_steps):
        if continuous_soc and previous_end is not None and start != previous_end + 1:
            raise ValueError("Continuous SOC requires consecutive episodes.")
        observation, _ = env.reset(
            seed=seed if episode == 0 else None,
            options={"evaluation": True, "continue_soc": episode > 0},
        )
        _check_episode(meta_env, start, end)
        if env.time_steps != end - start + 1:
            raise RuntimeError("Environment horizon does not cover the episode.")
        if callable(getattr(policy, "reset", None)):
            policy.reset()
        for timestep in range(start, end + 1):
            action, _ = policy.predict(observation, deterministic=True)
            observation, reward, terminated, truncated, info = env.step(action)
            if info["absolute_time_step"] != timestep:
                raise RuntimeError("Evaluation skipped or duplicated a timestep.")
            if truncated or bool(terminated) != (timestep == end):
                raise RuntimeError("Unexpected episode termination.")
            identity = dict(method=method, algorithm=algorithm,
                            operating_mode=env.operating_mode, episode=episode,
                            absolute_time_step=timestep, time_step=timestep - start)
            for name, device in info["devices"].items():
                capacity = env.batteries[name].capacity
                buildings.append({
                    **identity, "building_name": name,
                    **({key: device[key] for key in (
                        "action", "requested_flexibility", "action_projection",
                        "solar_generation", "pv_curtailment",
                    )} if "action" in device else {}),
                    **({"reward": float(reward)} if "action" in device else {}),
                    "battery_capacity": capacity,
                    "battery_charge": device["charge"],
                    "battery_discharge": device["discharge"],
                    "battery_energy_before": device["energy_before"],
                    "battery_energy_after": device["energy"],
                    "battery_soc_after": device["soc"],
                })
            portfolio.append({
                **identity,
                **{key: info[key] for key in (
                    "day_ahead_net_electricity_consumption",
                    "net_electricity_consumption_without_storage",
                    "net_electricity_consumption", "balancing_up",
                    "requested_flexibility", "aggregate_flexibility", "action_projection",
                    "balancing_down", "imbalance_long", "imbalance_short",
                    "real_time_profit", "terminal_energy_error",
                    "terminal_soc_penalty", "optimization_status",
                )},
                "reward": float(reward),
                "action": info["action"],
                "terminated": bool(terminated), "truncated": bool(truncated),
            })
        previous_end = end
    return _format_results(portfolio, buildings)


def _format_results(portfolio, buildings):
    """Aggregate device states once; market totals must occur once per timestep."""
    portfolio = pd.DataFrame(portfolio)
    buildings = pd.DataFrame(buildings)
    keys = ["episode", "absolute_time_step"]
    if portfolio.empty or buildings.empty:
        raise ValueError("Evaluation produced no results.")
    if portfolio.duplicated(keys).any() or buildings.duplicated(keys + ["building_name"]).any():
        raise ValueError("Duplicate evaluation records.")
    portfolio = portfolio.sort_values(keys).reset_index(drop=True)
    buildings = buildings.sort_values(keys + ["building_name"]).reset_index(drop=True)
    fields = ["battery_capacity", "battery_charge", "battery_discharge",
              "battery_energy_before", "battery_energy_after"]
    totals = buildings.groupby(keys, as_index=False)[fields].sum()
    if (buildings.groupby(keys).size() != buildings.building_name.nunique()).any():
        raise ValueError("A timestep is missing building results.")
    portfolio = portfolio.merge(totals, on=keys, how="outer", validate="one_to_one", indicator=True)
    if (portfolio["_merge"] != "both").any():
        raise ValueError("Portfolio and building results do not cover the same timesteps.")
    portfolio = portfolio.drop(columns="_merge")
    portfolio["battery_soc_after"] = np.divide(
        portfolio.battery_energy_after, portfolio.battery_capacity,
        out=np.zeros(len(portfolio)), where=portfolio.battery_capacity.to_numpy() > 0,
    )
    portfolio["imbalance_volume"] = portfolio.imbalance_long.abs() + portfolio.imbalance_short.abs()
    summary = portfolio.groupby("episode", as_index=False).agg(
        steps=("absolute_time_step", "size"),
        total_reward=("reward", "sum"),
        total_real_time_profit=("real_time_profit", "sum"),
        total_imbalance_volume=("imbalance_volume", "sum"),
        final_soc=("battery_soc_after", "last"),
        terminal_energy_error=("terminal_energy_error", "last"),
    )
    return portfolio, buildings, summary


def save_results(output_dir, results):
    """Write separate portfolio, building and episode tables to a new folder."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=False)
    for filename, frame in zip(
        ("test_results.csv", "building_results.csv", "episode_summary.csv"), results
    ):
        frame.to_csv(output_dir / filename, index=False)
    return output_dir


def evaluate_drl(run_dir, *, start, stop, device="auto", output_dir=None):
    """Load the saved final model and training settings; evaluate held-out data.

    Use a separate held-out window for tuning rather than selecting on test data.
    This version deliberately has no checkpoint/resume interface.
    """
    from .env.aggregator_env import AggregatorEnv

    _check_window(start, stop)
    run_dir = Path(run_dir)
    output_dir = Path(output_dir or run_dir / f"test_{start}_{stop}")
    if output_dir.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_dir}")
    if not (run_dir / "model.zip").is_file():
        raise FileNotFoundError(f"No completed model found in {run_dir}")
    saved = load_json(run_dir / "run_config.json")
    if saved["method"] != "drl":
        raise ValueError("Expected a DRL run.")
    config = RunConfig(**saved["config"])
    if (config.normalize and config.operating_mode == "ImbalanceVolume"
            and saved.get("normalized_volume_action_mapping")
            != AggregatorEnv.VOLUME_ACTION_MAPPING):
        raise ValueError("The saved volume action mapping differs from this environment; retrain the model.")
    if start < config.train_stop:
        raise ValueError("Test data must begin after the training window.")
    settings = OptimizerSettings.from_config(saved["settings"])
    parameters = load_json(run_dir / "normalizer.json")
    if parameters.get("full_observation_names") != list(AggregatorEnv.OBSERVATIONS):
        raise ValueError("Saved observation order differs from the current environment; retrain the model.")
    normalizer = None
    if config.normalize:
        normalizer = ({name: ObservationNormalizer(**bounds)
                       for name, bounds in parameters["local"].items()}
                      if parameters.get("local") else
                      ObservationNormalizer(tuple(parameters["low"]), tuple(parameters["high"])))
    meta_env = create_env(config, start, stop)
    env = None
    try:
        env = AggregatorEnv(meta_env, settings, normalizer=normalizer,
                            operating_mode=config.operating_mode, normalize=config.normalize,
                            central_agent=config.central_agent,
                            observation_variant=config.observation_variant,
                            soc_init_mode=config.soc_init_mode)
        if (list(env.batteries) != parameters.get("building_order")
                or list(env.observation_names) != parameters.get("observation_names")
                or list(env.OBSERVATIONS) != parameters.get("full_observation_names")
                or env.dt != parameters.get("dt")
                or {name: asdict(battery) for name, battery in env.batteries.items()}
                != parameters.get("batteries")):
            raise ValueError(
                "Observation layout, timestep or battery configuration differs from training. "
                "Older run artifacts require a fresh training run with these files."
            )
        model_class, _, _ = algorithm_spec(config.algorithm)
        model = model_class.load(run_dir / "model.zip", env=env, device=device)
        results = evaluate_policy(
            env, model, seed=config.seed, algorithm=config.algorithm,
            continuous_soc=True,
        )
        if not np.array_equal(results[0]["absolute_time_step"].to_numpy(), np.arange(start, stop)):
            raise RuntimeError("Evaluation skipped, duplicated or reordered test timesteps.")
    finally:
        if env is not None:
            env.close()
        meta_env.close()
    save_results(output_dir, results)
    save_json(output_dir / "evaluation_config.json", {
        "training_run": run_dir.resolve(), "start": start, "stop": stop,
        "device": device, "seed": config.seed,
        "initial_soc": "configured_initial_energy",
        "soc_continuity": "across_evaluation_episodes",
        "normalize": config.normalize,
        "terminal_soc_reference": "configured_initial_energy",
        "terminal_soc_rule": "none",
    })
    return results
