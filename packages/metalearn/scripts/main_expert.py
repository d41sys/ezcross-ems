"""Evaluate the expert without changing the DRL entry point.

    python main_expert.py --use-case 1
    python main_expert.py --use-case 3

Uses workflow.py for scenario loading, portfolio/building formatting and saving.
All stop indices are exclusive. The expert sees actual data for each daily
horizon; it does not use a trained model or observation normalization.
"""
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
import argparse

import numpy as np

from metalearn.workflow import (
    RunConfig, create_env, effective_settings, load_json, save_json, save_results,
    _check_episode, _check_window, _format_results,
)
from metalearn.utils.util_optimizer import OptimizerSettings, battery_from_building
from metalearn.agent.expert_agent import ExpertAgent


def evaluate_expert(config, settings, run_dir, *, start, stop, central_agent=True, use_case=None):
    """Optimize consecutive days and carry final energy into the next day.

    Evaluation has no terminal SOC target or penalty. Each portfolio market
    total appears once per timestep, independently of building count.
    """
    _check_window(start, stop)
    settings = replace(settings, terminal_soc_penalty=0.0)
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=False)
    portfolio, buildings, solver_results = [], [], []
    meta_env = create_env(config, start, stop, central_agent=central_agent)
    previous_end = None
    battery_state = None
    battery_parameters = None
    try:
        agent = ExpertAgent(meta_env, settings, operating_mode=config.operating_mode)
        settings = effective_settings(config, agent.settings)
        agent.settings = settings
        save_json(run_dir / "run_config.json", {
            "method": "expert", "config": asdict(config), "settings": asdict(settings),
            "use_case": use_case, "central_agent": central_agent,
            "test_start": start, "test_stop": stop,
            "information": "daily_perfect_foresight",
            "decision_scope": ("joint_per_building_dispatch" if settings.scheduling_mode == "aggregator"
                               else "independent_building_dispatch"),
            "soc_continuity": "across_evaluation_episodes",
            "initial_soc": "configured_initial_energy",
            "terminal_soc_reference": "configured_initial_energy",
            "terminal_soc_rule": "none",
        })
        for episode, (first, last) in enumerate(meta_env.episode_time_steps):
            if previous_end is not None and first != previous_end + 1:
                raise ValueError("Continuous SOC evaluation requires consecutive episodes.")
            meta_env.reset(seed=config.seed if episode == 0 else None)
            _check_episode(meta_env, first, last)
            batteries = {b.name: battery_from_building(b) for b in meta_env.buildings}
            parameters = {name: (b.capacity, b.nominal_power, b.min_soc,
                                 b.efficiency, b.initial_energy)
                          for name, b in batteries.items()}
            initial_energy = None
            if battery_state is not None:
                if set(batteries) != set(battery_state):
                    raise ValueError("Buildings changed during continuous SOC evaluation.")
                if parameters != battery_parameters:
                    raise ValueError("Battery configuration changed during continuous SOC evaluation.")
                initial_energy = battery_state
            agent.reset()
            solutions = agent.solve(initial_energy=initial_energy)
            for scope, result in solutions.items():
                solver_results.append({
                    "episode": episode, "scope": scope, "status": result.status_name,
                    "objective": result.objective, "mip_gap": result.mip_gap,
                })
                if not result.solved:
                    raise RuntimeError(f"Expert episode {episode}: {result.status_name}")

            final_state = {}
            for t, timestep in enumerate(range(first, last + 1)):
                identity = dict(method="expert", algorithm="expert", operating_mode=config.operating_mode,
                                episode=episode, absolute_time_step=timestep, time_step=t)
                row = {**identity, **dict.fromkeys((
                    "day_ahead_net_electricity_consumption", "net_electricity_consumption",
                    "net_electricity_consumption_without_storage", "balancing_up", "balancing_down",
                    "imbalance_long", "imbalance_short", "real_time_profit", "reward",
                    "terminal_energy_error", "terminal_soc_penalty",
                ), 0.0)}
                for result in solutions.values():
                    market = result.variables["market"]
                    for field in ("day_ahead_net_electricity_consumption", "net_electricity_consumption",
                                  "real_time_profit", "reward", "terminal_energy_error", "terminal_soc_penalty"):
                        row[field] += float(market[field][t])
                    for field, group, direction in (
                        ("balancing_up", "balancing", "positive"),
                        ("balancing_down", "balancing", "negative"),
                        ("imbalance_long", "imbalance", "positive"),
                        ("imbalance_short", "imbalance", "negative"),
                    ):
                        row[field] += float(market[group][direction][t])
                    for name, item in result.variables["buildings"].items():
                        row["net_electricity_consumption_without_storage"] += float(
                            item["non_shiftable_load"][t] - item["solar_generation"][t]
                        )
                        battery = item["battery"]
                        buildings.append({
                            **identity, "building_name": name,
                            "battery_capacity": float(battery["capacity"]),
                            "battery_charge": float(battery["charge"][t]),
                            "battery_discharge": float(battery["discharge"][t]),
                            "battery_energy_before": float(battery["energy"][t]),
                            "battery_energy_after": float(battery["energy"][t + 1]),
                            "battery_soc_after": float(battery["soc"][t + 1]),
                        })
                        if timestep == first:
                            expected = (initial_energy[name] if initial_energy is not None
                                        else batteries[name].initial_energy)
                            if not np.isclose(battery["energy"][0], expected, rtol=0, atol=1e-6):
                                raise RuntimeError(f"Initial energy mismatch for {name}.")
                        if timestep == last:
                            final_state[name] = float(battery["energy"][-1])
                row["grid_import"] = max(row["net_electricity_consumption"], 0.0)
                row["grid_export"] = max(-row["net_electricity_consumption"], 0.0)
                row["terminal_penalty_weight"] = 1.0
                row["weighted_terminal_soc_penalty"] = row["terminal_soc_penalty"]
                row["aggregate_flexibility"] = (row["net_electricity_consumption"]
                                                - row["net_electricity_consumption_without_storage"])
                # Scalar DRL action/projection have no counterpart in a jointly solved schedule.
                row["terminated"], row["truncated"] = timestep == last, False
                portfolio.append(row)
            battery_state, battery_parameters, previous_end = final_state, parameters, last
    finally:
        meta_env.close()
        save_json(run_dir / "solver_results.json", solver_results)
    results = _format_results(portfolio, buildings)
    if not np.array_equal(results[0].absolute_time_step.to_numpy(), np.arange(start, stop)):
        raise RuntimeError("Evaluation skipped or duplicated timesteps.")
    output_dir = save_results(run_dir / f"test_{start}_{stop}", results)
    save_json(output_dir / "evaluation_config.json", {
        "method": "expert", "start": start, "stop": stop, "seed": config.seed,
        "operating_mode": config.operating_mode, "use_case": use_case,
        "central_agent": central_agent,
        "soc_continuity": "across_evaluation_episodes",
        "initial_soc": "configured_initial_energy",
        "terminal_soc_reference": "configured_initial_energy",
    })
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).parent / "runs" / "use_cases.json")
    parser.add_argument("--use-case", "--use_case", dest="use_case", choices=("1", "2", "3"), default="1")
    parser.add_argument("--central-agent", "--central_agent", dest="central_agent",
                        action=argparse.BooleanOptionalAction, default=True,
                        help="Controls the scenario source's observation layout; the expert's dispatch scope follows scheduling_mode.")
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--solver-time-limit", type=float, default=120)
    parser.add_argument("--mip-gap", type=float)
    parser.add_argument("--solver-verbose", action="store_true")
    args = parser.parse_args(argv)

    saved = load_json(args.config)
    case = saved["use_cases"][args.use_case]
    start, stop = case["test_start"], case["test_stop"]
    _check_window(start, stop)
    if not 0 <= case["train_start"] < case["train_stop"] <= start < stop:
        raise ValueError("Require 0 <= train_start < train_stop <= test_start < test_stop.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    run_dir = args.run_dir or Path("runs") / "expert" / f"use_case_{args.use_case}" / stamp
    results = {}
    for operating_mode in saved["scenarios"]:
        config = RunConfig(
            dataset=saved["dataset"], buildings=case["buildings"], operating_mode=operating_mode,
            episode_steps=saved["episode_steps"], seconds_per_time_step=saved["seconds_per_time_step"],
            seed=saved["seed"], train_start=case["train_start"], train_stop=case["train_stop"],
            central_agent=args.central_agent if len(case["buildings"]) > 1 else True,
        )
        settings = OptimizerSettings.from_config(
            saved["optimizer"],
            scheduling_mode="building" if len(config.buildings) == 1 else "aggregator",
            time_steps=config.episode_steps,
            grid_import_nominal_power=case["grid_import_nominal_power"],
            grid_export_nominal_power=case["grid_export_nominal_power"],
            time_limit=args.solver_time_limit, mip_gap=args.mip_gap, verbose=args.solver_verbose,
        )
        scenario_dir = run_dir / operating_mode
        portfolio, buildings, summary = evaluate_expert(
            config, settings, scenario_dir, start=start, stop=stop,
            central_agent=config.central_agent, use_case=args.use_case,
        )
        results[operating_mode] = portfolio, buildings, summary
        print(f"Mode: {operating_mode} | Episodes: {len(summary)} | Timesteps: {len(portfolio)}")
        print(f"Real-time profit: {portfolio.real_time_profit.sum():.6f}")
        balancing_volume = (portfolio.balancing_up + portfolio.balancing_down).sum()
        print(f"Total balancing volume: {balancing_volume:.6f} kWh")
        print(f"Imbalance volume: {portfolio.imbalance_volume.sum():.6f} kWh")
        print(f"Total reward: {portfolio.reward.sum():.6f}")
        print(f"Results: {(scenario_dir / f'test_{start}_{stop}').resolve()}")
    return results


if __name__ == "__main__":
    main()
