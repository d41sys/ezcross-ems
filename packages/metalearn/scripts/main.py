"""Train and test DRL with one command from the project root.

    python main.py --operating-mode ImbalanceVolume
    python main.py --algorithm MoE-PPO --operating-mode MultiMarketCost
    python main.py --use-case 1 --evaluate-only --run-dir runs/my_run

Place the matching workflow.py in metalearn/. Use the revised environment and
utilities. Stop indices are exclusive. Grid/market limits are kW.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--algorithm", choices=["PPO", "MoE-PPO"], default="PPO")
    parser.add_argument("--operating-mode", "--operating_mode", default="ImbalanceVolume",
                        choices=["ImbalanceVolume", "ImbalanceCost", "MultiMarketCost"])
    parser.add_argument("--config", type=Path, default=Path(__file__).parent / "runs" / "use_cases.json")
    parser.add_argument("--use-case", "--use_case", dest="use_case", choices=("1", "2", "3"), default="1")
    parser.add_argument("--central-agent", "--central_agent", dest="central_agent",
                        action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--observation-variant", type=int, choices=(1, 2, 3, 4, 5), default=3,
                        help="1: DA/net/deviation; 2: DA/net; 3: deviation; 4: variant 3 without battery energy; 5: variant 3 without flexibility (plus time and mode prices).")
    parser.add_argument("--total-timesteps", type=int, default=960000)
    parser.add_argument("--device", choices=["cpu", "cuda", "auto"], default="cuda")
    parser.add_argument("--run-dir", type=Path,
                        help="New training directory; defaults to a timestamped path in runs/.")
    parser.add_argument("--evaluate-only", action="store_true",
                        help="Use the model, mode and settings saved in run-dir; skip training.")
    parser.add_argument("--output-dir", type=Path,
                        help="Optional new evaluation directory; defaults to one inside the run.")
    parser.add_argument("--model-parameters", type=Path,
                        help="Optional JSON object of PPO/MoE-PPO training parameter overrides.")
    parser.add_argument("--soc-init-mode", choices=("mixed", "fixed", "random"), default="random",
                        help="Training SOC starts: mixed, fixed or random (default).")
    parser.add_argument("--normalize", action=argparse.BooleanOptionalAction, default=True,
                        help="Normalize observations and actions; volume actions use the current imbalance as their scale. Disable for physical scales.")
    parser.add_argument("--solver-time-limit", type=float, default=120)
    parser.add_argument("--solver-verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.evaluate_only:
        if args.run_dir is None:
            parser.error("--evaluate-only requires --run-dir.")
        if args.model_parameters is not None:
            parser.error("--model-parameters applies only to training.")
    return args


def _configuration(args):
    from metalearn.workflow import RunConfig, load_json
    from metalearn.utils.util_optimizer import OptimizerSettings

    shared = load_json(args.config)
    case = shared["use_cases"][args.use_case]
    args.test_start, args.test_stop = case["test_start"], case["test_stop"]
    if not 0 <= case["train_start"] < case["train_stop"] <= args.test_start < args.test_stop:
        raise ValueError("Require 0 <= train_start < train_stop <= test_start < test_stop.")
    config = RunConfig(
        dataset=shared["dataset"], buildings=tuple(case["buildings"]),
        operating_mode=args.operating_mode, episode_steps=shared["episode_steps"],
        seconds_per_time_step=shared["seconds_per_time_step"], seed=shared["seed"],
        algorithm=args.algorithm, device=args.device,
        train_start=case["train_start"], train_stop=case["train_stop"],
        total_timesteps=args.total_timesteps, normalize=args.normalize,
        central_agent=args.central_agent if len(case["buildings"]) > 1 else True,
        observation_variant=args.observation_variant,
        soc_init_mode=args.soc_init_mode,
    )
    settings = OptimizerSettings.from_config(
        shared["optimizer"],
        scheduling_mode="building" if len(config.buildings) == 1 else "aggregator",
        time_steps=config.episode_steps,
        grid_import_nominal_power=case["grid_import_nominal_power"],
        grid_export_nominal_power=case["grid_export_nominal_power"],
        intraday_market_limit=0,
        imbalance_market_limit=case["grid_import_nominal_power"],
        # AggregatorEnv derives the balancing limit from the selected batteries.
        time_limit=args.solver_time_limit, verbose=args.solver_verbose,
    )
    return config, settings


def main(argv=None):
    args = parse_args(argv)
    from metalearn.workflow import train_drl, evaluate_drl, load_json

    config, settings = _configuration(args)
    if args.evaluate_only:
        # Training inputs, including operating mode, come from this saved run.
        saved = load_json(args.run_dir / "run_config.json")
        if saved["config"].get("central_agent", True) != config.central_agent:
            raise ValueError("Selected central_agent setting differs from saved run.")
        for field in ("dataset", "buildings", "operating_mode", "episode_steps", "seconds_per_time_step",
                      "train_start", "train_stop", "seed"):
            expected = list(config.buildings) if field == "buildings" else getattr(config, field)
            if saved["config"][field] != expected:
                raise ValueError(f"Selected use case/mode differs from saved run: {field}.")
        for field in ("grid_import_nominal_power", "grid_export_nominal_power"):
            if saved["settings"][field] != getattr(settings, field):
                raise ValueError(f"Selected use-case grid limit differs from saved run: {field}.")
        operating_mode = saved["config"]["operating_mode"]
        run_dir = args.run_dir
    else:
        parameters = load_json(args.model_parameters) if args.model_parameters else None
        if parameters is not None and not isinstance(parameters, dict):
            raise ValueError("model-parameters must contain a JSON object.")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        run_dir = args.run_dir or (Path("runs") / config.algorithm / f"use_case_{args.use_case}"
                                   / config.operating_mode / timestamp)
        operating_mode = config.operating_mode
        # Catch an existing output directory before spending time training.
        if args.output_dir is not None and args.output_dir.exists():
            raise FileExistsError(f"Evaluation output already exists: {args.output_dir}")
        print(f"Training run: {run_dir.resolve()}")
        train_drl(config, settings, run_dir, model_kwargs=parameters)

    test_start = args.test_start
    results = evaluate_drl(
        run_dir, start=test_start, stop=args.test_stop,
        device=args.device, output_dir=args.output_dir,
    )
    portfolio, _, summary = results
    print(f"Operating mode: {operating_mode}")
    print(f"Evaluated episodes: {len(summary)} | Timesteps: {len(portfolio)}")
    print(f"Real-time profit: {portfolio['real_time_profit'].sum():.6f}")
    print(f"Imbalance volume: {portfolio['imbalance_volume'].sum():.6f} kWh")
    balancing_volume = (portfolio.balancing_up + portfolio.balancing_down).sum()
    print(f"Total balancing volume: {balancing_volume:.6f} kWh")
    print(f"Total reward: {portfolio['reward'].sum():.6f}")
    output_dir = args.output_dir or run_dir / f"test_{test_start}_{args.test_stop}"
    print(f"Results: {output_dir.resolve()}")
    return results


if __name__ == "__main__":
    main()
