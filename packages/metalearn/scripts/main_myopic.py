"""Evaluate one-step optimization using the shared DRL evaluation workflow.

    python main_myopic.py --use-case 1 --operating-mode MultiMarketCost
    python main_myopic.py --use-case 3

Evaluation starts at configured SOC; subsequent days inherit the previous day's
final SOC. No training or normalization fit is needed. Stop indices are exclusive.
"""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from metalearn.agent.myopic_agent import MyopicAgent
from metalearn.env.aggregator_env import AggregatorEnv
from metalearn.utils.util_optimizer import OptimizerSettings
from metalearn.workflow import (
    RunConfig, create_env, effective_settings, evaluate_policy, save_json, load_json,
    save_results, _check_window,
)


def evaluate_myopic(config, settings, run_dir, *, start, stop):
    """Use physical scales and the same result tables as DRL, with continuous SOC."""
    _check_window(start, stop)
    if config.normalize:
        raise ValueError("Use normalize=False for this training-free entry point.")
    settings = effective_settings(config, settings)
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=False)
    metadata = {
        "method": "myopic", "information": "current_step_only",
        "decision_scope": "aggregate_action_with_fixed_allocation",
        "soc_continuity": "across_evaluation_episodes",
        "initial_soc": "configured_initial_energy",
        "terminal_soc_reference": "configured_initial_energy",
        "terminal_soc_rule": "none",
    }
    meta_env = create_env(config, start, stop)
    env = None
    try:
        env = AggregatorEnv(meta_env, settings, normalize=False,
                            operating_mode=config.operating_mode,
                            observation_variant=config.observation_variant)
        save_json(run_dir / "run_config.json", {
            **metadata, "config": asdict(config), "settings": asdict(env.settings),
            "test_start": start, "test_stop": stop,
        })
        agent = MyopicAgent(env)
        results = evaluate_policy(env, agent, seed=config.seed, method="myopic",
                                  algorithm="myopic", continuous_soc=True)
        if not np.array_equal(results[0].absolute_time_step.to_numpy(), np.arange(start, stop)):
            raise RuntimeError("Evaluation skipped or duplicated timesteps.")
    finally:
        if env is not None:
            env.close()
        meta_env.close()
    output_dir = save_results(run_dir / f"test_{start}_{stop}", results)
    save_json(output_dir / "evaluation_config.json", {
        **metadata, "start": start, "stop": stop, "seed": config.seed,
        "operating_mode": config.operating_mode, "normalize": False,
    })
    return results


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).parent / "runs" / "use_cases.json")
    parser.add_argument("--use-case", "--use_case", dest="use_case", choices=("1", "2", "3"), default="1")
    parser.add_argument("--operating-mode", "--operating_mode", default="MultiMarketCost",
                        choices=["ImbalanceVolume", "ImbalanceCost", "MultiMarketCost"])
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--solver-time-limit", type=float, default=120)
    parser.add_argument("--solver-verbose", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    shared = load_json(args.config)
    case = shared["use_cases"][args.use_case]
    start, stop = case["test_start"], case["test_stop"]
    if not 0 <= case["train_start"] < case["train_stop"] <= start < stop:
        raise ValueError("Require 0 <= train_start < train_stop <= test_start < test_stop.")
    config = RunConfig(
        dataset=shared["dataset"], buildings=tuple(case["buildings"]),
        operating_mode=args.operating_mode, episode_steps=shared["episode_steps"],
        seconds_per_time_step=shared["seconds_per_time_step"], seed=shared["seed"],
        train_start=case["train_start"], train_stop=case["train_stop"], normalize=False,
    )
    settings = OptimizerSettings.from_config(
        shared["optimizer"],
        scheduling_mode="building" if len(config.buildings) == 1 else "aggregator",
        time_steps=config.episode_steps, intraday_market_limit=0,
        grid_import_nominal_power=case["grid_import_nominal_power"],
        grid_export_nominal_power=case["grid_export_nominal_power"],
        imbalance_market_limit=case["grid_import_nominal_power"],
        # AggregatorEnv derives balancing capacity from the selected batteries.
        time_limit=args.solver_time_limit, verbose=args.solver_verbose,
    )
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    run_dir = args.run_dir or (Path("runs") / "myopic" / f"use_case_{args.use_case}"
                               / config.operating_mode / timestamp)
    results = evaluate_myopic(config, settings, run_dir, start=start, stop=stop)
    portfolio, _, summary = results
    print(f"Operating mode: {config.operating_mode}")
    print(f"Evaluated episodes: {len(summary)} | Timesteps: {len(portfolio)}")
    print(f"Real-time profit: {portfolio.real_time_profit.sum():.6f}")
    print(f"Imbalance volume: {portfolio.imbalance_volume.sum():.6f} kWh")
    balancing_volume = (portfolio.balancing_up + portfolio.balancing_down).sum()
    print(f"Total balancing volume: {balancing_volume:.6f} kWh")
    print(f"Total reward: {portfolio.reward.sum():.6f}")
    print(f"Results: {(run_dir / f'test_{start}_{stop}').resolve()}")
    return results


if __name__ == "__main__":
    main()
