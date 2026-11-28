"""Locate and load comparable evaluation results from ``runs/``."""
from pathlib import Path
import re

import pandas as pd


_TIMESTAMP = re.compile(r"^\d{8}_\d{6}(?:_\d+)?$")
_MODES = {"ImbalanceVolume", "ImbalanceCost", "MultiMarketCost"}


def _name(value, label):
    value = str(value)
    if not value or Path(value).name != value:
        raise ValueError(f"{label} must be one folder name.")
    return value


def find_test_results(agent, use_case, operating_mode, *, runs_dir="runs"):
    """Return the latest run's ``test_results.csv`` path.

    Supported layouts are::

        runs/<agent>/use_case_<n>/<mode>/<timestamp>/<test_period>/test_results.csv
        runs/expert/use_case_<n>/<timestamp>/<mode>/<test_period>/test_results.csv

    ``use_case`` accepts either ``1`` or ``use_case_1``. When the latest run
    contains multiple test periods, the latest period by its numeric stop/start
    indices is selected deterministically.
    """
    agent = _name(agent, "agent")
    mode = _name(operating_mode, "operating_mode")
    if mode not in _MODES:
        raise ValueError(f"operating_mode must be one of {sorted(_MODES)}.")
    use_case = _name(use_case, "use_case")
    case = use_case if use_case.startswith("use_case_") else f"use_case_{use_case}"
    root = Path(runs_dir)

    run_patterns = [f"{agent}/{case}/{mode}/*"]
    if agent.casefold() == "expert":
        run_patterns.append(f"{agent}/{case}/*/{mode}")

    runs = {}
    for pattern in run_patterns:
        for path in root.glob(pattern):
            timestamp = path.name if path.name != mode else path.parent.name
            if path.is_dir() and _TIMESTAMP.fullmatch(timestamp):
                runs[(timestamp, str(path))] = path
    if not runs:
        expected = root / agent / case
        raise FileNotFoundError(
            f"No timestamped {mode} run found for {agent!r}, {case!r} under {expected}."
        )

    run = runs[max(runs)]
    results = list(run.glob("test_*/test_results.csv"))
    if not results:
        raise FileNotFoundError(f"No test_results.csv found in latest run: {run}")

    def period_key(path):
        match = re.fullmatch(r"test_(\d+)_(\d+)", path.parent.name)
        return ((int(match.group(2)), int(match.group(1))) if match else (-1, -1),
                path.parent.name)

    return max(results, key=period_key)


def load_test_results(agent, use_case, operating_mode, *, runs_dir="runs"):
    """Load the latest matching result as a consistently identified DataFrame."""
    path = find_test_results(agent, use_case, operating_mode, runs_dir=runs_dir)
    results = pd.read_csv(path)
    required = {"absolute_time_step", "operating_mode", "reward"}
    missing = required.difference(results.columns)
    if missing:
        raise ValueError(f"{path} is missing required columns: {sorted(missing)}")
    if not results.empty and not results["operating_mode"].eq(operating_mode).all():
        raise ValueError(f"Result contents do not match {operating_mode!r}: {path}")

    case = str(use_case)
    case = case if case.startswith("use_case_") else f"use_case_{case}"
    results = results.copy()
    results["agent"] = str(agent)
    results["use_case"] = case
    results["run_timestamp"] = next(
        part for part in path.parts if _TIMESTAMP.fullmatch(part)
    )
    results["test_period"] = path.parent.name
    metadata = ["agent", "use_case", "operating_mode", "run_timestamp", "test_period"]
    results = results[metadata + [column for column in results if column not in metadata]]
    results.attrs["source_path"] = path
    return results